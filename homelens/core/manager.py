"""HomeCore：适配器生命周期、故障隔离、状态缓存、统一控制与事件发布。"""
from __future__ import annotations

import copy
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any

from ..adapters import registry
from ..adapters.base import AdapterContext, AdapterMeta, PlatformAdapter, ConfigField
from . import models
from .bus import EventBus
from .models import CapabilityError, Device, validate_value
from .store import Store


class DeviceNotFound(KeyError):
    pass


class AdapterExecutionError(RuntimeError):
    pass


class PlatformNotFound(KeyError):
    pass


@dataclass
class PlatformState:
    cls: type[PlatformAdapter]
    enabled: bool = False
    adapter: PlatformAdapter | None = None
    status: str = "disabled"          # disabled | connecting | connected | error
    last_error: str = ""
    last_poll_at: float | None = None
    last_success_at: float | None = None
    consecutive_failures: int = 0
    devices: dict[str, Device] = field(default_factory=dict)
    next_poll_at: float = 0.0
    polling: bool = False


class HomeCore:
    """核心管理器：不认识任何具体品牌，所有平台通过适配器注册表接入。"""

    def __init__(self, store: Store, bus: EventBus | None = None, *,
                 auto_start: bool = True, poll_interval: float = 2.0,
                 services: dict[str, Any] | None = None) -> None:
        self.store = store
        self.bus = bus or EventBus()
        self.poll_interval = poll_interval
        # 宿主注入的进程内服务（如 "power": 内嵌 PowerLens 的 PowerService）；核心本身不认识具体实现
        self.services: dict[str, Any] = dict(services or {})
        registry.ensure_builtin_loaded()
        self._lock = threading.RLock()
        self._platforms: dict[str, PlatformState] = {}
        self._oauth_states: dict[str, dict[str, Any]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._load_platforms()
        if auto_start:
            self.start()

    # ------------------------------------------------------------------ setup
    def _load_platforms(self) -> None:
        cfg = self.store.load_config()
        pcfg = cfg.setdefault("platforms", {})
        changed = False
        for pid in registry.all_ids():
            cls = registry.get(pid)
            assert cls is not None
            entry = pcfg.get(pid)
            if not isinstance(entry, dict):
                entry = {"enabled": pid == "demo", "config": {}}
                pcfg[pid] = entry
                changed = True
            entry.setdefault("enabled", pid == "demo")
            entry.setdefault("config", {})
            # 补齐适配器新增的配置字段默认值
            defaults = cls.default_config()
            for k, v in defaults.items():
                if k not in entry["config"]:
                    entry["config"][k] = v
            self._platforms[pid] = PlatformState(cls=cls, enabled=bool(entry.get("enabled")))
        if changed:
            self.store.save_config(cfg)

    def start(self) -> None:
        with self._lock:
            for pid, ps in self._platforms.items():
                if ps.enabled:
                    self._start_instance(pid)
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._poll_loop, name="homelens-poll", daemon=True)
                self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
        with self._lock:
            for ps in self._platforms.values():
                if ps.adapter is not None:
                    try:
                        ps.adapter.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    ps.adapter = None
                    ps.status = "disabled" if not ps.enabled else ps.status

    # ------------------------------------------------------------------ config helpers
    def _platform_entry(self, pid: str) -> dict[str, Any]:
        cfg = self.store.load_config()
        return cfg.setdefault("platforms", {}).setdefault(pid, {"enabled": False, "config": {}})

    def _merged_config(self, pid: str, incoming: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
        cls = registry.get(pid)
        if cls is None:
            raise PlatformNotFound(pid)
        merged = copy.deepcopy(base if base is not None else self._platform_entry(pid).get("config", {}))
        incoming = incoming or {}
        for f in cls.meta.config_fields:
            if f.key not in incoming:
                continue
            val = incoming[f.key]
            if f.secret:
                # 留空 / 掩码表示保持原值
                if val in (None, "", "••••••••"):
                    continue
                merged[f.key] = str(val)
            elif f.type == "bool":
                merged[f.key] = bool(val)
            elif f.type == "number":
                if val in (None, ""):
                    merged[f.key] = cls.default_config().get(f.key, 0)
                else:
                    try:
                        merged[f.key] = float(val) if ("." in str(val)) else int(val)
                    except (TypeError, ValueError):
                        raise ValueError(f"配置项 {f.label} 需要数字") from None
            else:
                merged[f.key] = "" if val is None else str(val).strip()
        # 保留未知的运行时键（如 expires_at）
        for k, v in (base or {}).items():
            merged.setdefault(k, v)
        return merged

    def _persist_adapter_config(self, pid: str, updates: dict[str, Any]) -> None:
        with self._lock:
            cfg = self.store.load_config()
            entry = cfg.setdefault("platforms", {}).setdefault(pid, {"enabled": False, "config": {}})
            entry.setdefault("config", {}).update(updates)
            self.store.save_config(cfg)
            if pid in self._platforms and self._platforms[pid].adapter is not None:
                # 让运行中的实例也拿到最新 token
                self._platforms[pid].adapter.config.update(updates)

    def _ctx(self) -> AdapterContext:
        return AdapterContext(str(self.store.root), persist=self._persist_adapter_config, services=self.services)

    # ------------------------------------------------------------------ instance lifecycle
    def _stop_instance(self, pid: str) -> None:
        ps = self._platforms[pid]
        if ps.adapter is not None:
            try:
                ps.adapter.stop()
            except Exception:  # noqa: BLE001
                pass
        ps.adapter = None
        ps.devices = {}
        ps.polling = False
        ps.consecutive_failures = 0
        ps.last_error = ""

    def _start_instance(self, pid: str) -> None:
        ps = self._platforms[pid]
        self._stop_instance(pid)
        entry = self._platform_entry(pid)
        config = dict(entry.get("config") or {})
        adapter = ps.cls(config, self._ctx())
        ps.adapter = adapter
        ps.status = "connecting"
        ps.next_poll_at = 0.0
        try:
            adapter.start()
        except Exception as exc:  # noqa: BLE001
            ps.status = "error"
            ps.last_error = f"启动失败：{exc}"
            self.bus.publish("platforms_changed", {"platform": pid, "status": ps.status})
            return
        # 立即同步拉一次（HA / 海尔 / PowerLens 首次发现延迟可接受；超时由适配器内部处理）
        ps.polling = True
        self._poll_one(pid)

    def _sync_config_to_instances(self, pid: str) -> None:
        entry = self._platform_entry(pid)
        ps = self._platforms[pid]
        if ps.adapter is not None:
            ps.adapter.config.update(entry.get("config") or {})

    # ------------------------------------------------------------------ public: platforms
    @staticmethod
    def _public_config(meta: AdapterMeta, cfg: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        out: dict[str, Any] = {}
        secrets_set: list[str] = []
        for f in meta.config_fields:
            v = cfg.get(f.key, "")
            if f.secret:
                if v:
                    secrets_set.append(f.key)
                out[f.key] = ""
            else:
                out[f.key] = v
        return out, secrets_set

    def list_platforms(self) -> list[dict[str, Any]]:
        with self._lock:
            result: list[dict[str, Any]] = []
            for pid, ps in self._platforms.items():
                meta = ps.cls.meta.to_dict()
                entry = self._platform_entry(pid)
                public_cfg, secrets_set = self._public_config(ps.cls.meta, entry.get("config") or {})
                detail = {}
                if ps.adapter is not None:
                    try:
                        detail = ps.adapter.status_detail()
                    except Exception:  # noqa: BLE001
                        detail = {}
                devices = list(ps.devices.values())
                result.append({
                    "meta": meta,
                    "id": pid,
                    "enabled": ps.enabled,
                    "status": "disabled" if not ps.enabled else ps.status,
                    "last_error": ps.last_error,
                    "last_poll_at": ps.last_poll_at,
                    "last_success_at": ps.last_success_at,
                    "device_count": len(devices),
                    "online_count": sum(1 for d in devices if d.online),
                    "config": public_cfg,
                    "secrets_set": secrets_set,
                    "detail": detail,
                })
            return result

    def get_platform(self, pid: str) -> dict[str, Any]:
        for p in self.list_platforms():
            if p["id"] == pid:
                return p
        raise PlatformNotFound(pid)

    def set_platform(self, pid: str, *, enabled: bool | None = None, config: dict[str, Any] | None = None) -> dict[str, Any]:
        if pid not in self._platforms:
            raise PlatformNotFound(pid)
        with self._lock:
            cfg = self.store.load_config()
            entry = cfg.setdefault("platforms", {}).setdefault(pid, {"enabled": False, "config": {}})
            old_cfg = entry.setdefault("config", {})
            if config is not None:
                entry["config"] = self._merged_config(pid, config, base=old_cfg)
            if enabled is not None:
                entry["enabled"] = bool(enabled)
            self.store.save_config(cfg)
            ps = self._platforms[pid]
            ps.enabled = bool(entry["enabled"])
            if ps.enabled:
                self._start_instance(pid)
            else:
                self._stop_instance(pid)
                ps.status = "disabled"
                ps.last_poll_at = None
                ps.last_success_at = None
        self.bus.publish("platforms_changed", {"platform": pid, "enabled": ps.enabled, "status": ps.status})
        self.bus.publish("devices_changed", {"reason": "platform", "platform": pid})
        return self.get_platform(pid)

    def test_platform(self, pid: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
        if pid not in self._platforms:
            raise PlatformNotFound(pid)
        cls = self._platforms[pid].cls
        try:
            merged = self._merged_config(pid, config or {})
        except ValueError as exc:
            return {"ok": False, "message": str(exc)}
        ctx = self._ctx()
        # 自检不落盘 token
        class _NoPersistCtx(AdapterContext):
            def save_config(self, platform_id: str, updates: dict[str, Any]) -> None:  # noqa: D401
                self.__dict__.setdefault("_tmp", {}).update(updates)
        nctx = _NoPersistCtx(str(self.store.root))
        adapter = cls(merged, nctx)
        try:
            ok, msg = adapter.test()
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, f"自检异常：{exc}"
        return {"ok": ok, "message": msg}

    # ------------------------------------------------------------------ public: OAuth
    def begin_oauth(self, pid: str, redirect_uri: str) -> str:
        if pid not in self._platforms:
            raise PlatformNotFound(pid)
        cls = self._platforms[pid].cls
        if not cls.meta.supports_oauth:
            raise ValueError(f"{cls.meta.name} 不支持 OAuth 授权")
        merged = self._merged_config(pid, {})
        adapter = cls(merged, self._ctx())
        state = f"{pid}-" + __import__("os").urandom(12).hex()
        url = adapter.authorize_url(redirect_uri, state)
        if not url:
            raise ValueError("适配器未返回授权地址，请检查必填配置")
        self._oauth_states[state] = {"platform": pid, "redirect_uri": redirect_uri, "ts": time.time()}
        return url

    def complete_oauth(self, pid: str, query: dict[str, list[str]], fallback_redirect: str = "") -> dict[str, Any]:
        if pid not in self._platforms:
            raise PlatformNotFound(pid)
        state = (query.get("state") or [""])[0]
        pending = self._oauth_states.pop(state, None)
        if pending is None:
            raise ValueError("OAuth state 无效或已过期，请重新发起授权")
        if pending["platform"] != pid:
            raise ValueError("OAuth state 与平台不匹配")
        if time.time() - pending["ts"] > 600:
            raise ValueError("授权超时，请重新发起")
        redirect_uri = pending["redirect_uri"] or fallback_redirect
        merged = self._merged_config(pid, {})
        ctx = self._ctx()
        adapter = self._platforms[pid].cls(merged, ctx)
        result = adapter.handle_oauth_callback(query, redirect_uri)
        # 令牌已通过 ctx.save_config 落盘；重启实例并自动启用
        self.set_platform(pid, enabled=True, config=None)
        return result

    # ------------------------------------------------------------------ polling
    def trigger_poll(self, pid: str | None = None) -> None:
        with self._lock:
            targets = [pid] if pid else list(self._platforms.keys())
            for p in targets:
                if p in self._platforms and self._platforms[p].enabled:
                    self._platforms[p].next_poll_at = 0.0

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            now = time.time()
            due: list[str] = []
            with self._lock:
                for pid, ps in self._platforms.items():
                    if ps.enabled and ps.adapter is not None and not ps.polling and now >= ps.next_poll_at:
                        ps.polling = True
                        due.append(pid)
            for pid in due:
                threading.Thread(target=self._poll_one, args=(pid,), name=f"poll-{pid}", daemon=True).start()
            self._stop.wait(0.2)

    def _poll_one(self, pid: str) -> None:
        ps = self._platforms.get(pid)
        if ps is None or ps.adapter is None:
            return
        adapter = ps.adapter
        started = time.time()
        try:
            devices = adapter.poll()
            error: str | None = None
            if not isinstance(devices, list):
                raise RuntimeError("适配器 poll() 未返回列表")
        except Exception as exc:  # noqa: BLE001
            devices = None
            error = str(exc) or exc.__class__.__name__
        with self._lock:
            ps = self._platforms.get(pid)
            if ps is None or ps.adapter is not adapter:
                return
            ps.last_poll_at = started
            ps.polling = False
            ps.next_poll_at = time.time() + self.poll_interval
            if error is not None:
                ps.consecutive_failures += 1
                ps.last_error = error[:400]
                was_connected = ps.status == "connected"
                ps.status = "error"
                for d in ps.devices.values():
                    d.online = False
                if was_connected or ps.consecutive_failures == 1:
                    self.bus.publish("platforms_changed", {"platform": pid, "status": "error", "error": ps.last_error})
                    self.bus.publish("devices_changed", {"reason": "poll_error", "platform": pid})
                return
            old_devices = ps.devices
            new_devices: dict[str, Device] = {}
            for d in devices:
                if not isinstance(d, Device):
                    continue
                if not d.id.startswith(f"{pid}:"):
                    d.id = f"{pid}:{d.native_id}"
                d.platform = pid
                prev = old_devices.get(d.id)
                if prev is not None:
                    # 保留上一轮已知的稳定元数据（如房间），并合并状态
                    if not d.room and prev.room:
                        d.room = prev.room
                    merged_state = dict(prev.state)
                    merged_state.update(d.state)
                    d.state = merged_state
                d.last_seen = time.time()
                new_devices[d.id] = d
            ps.devices = new_devices
            ps.consecutive_failures = 0
            was = ps.status
            ps.status = "connected"
            ps.last_error = ""
            ps.last_success_at = time.time()
        if was != "connected":
            self.bus.publish("platforms_changed", {"platform": pid, "status": "connected"})
        self.bus.publish("devices_changed", {"reason": "poll", "platform": pid})

    # ------------------------------------------------------------------ public: devices
    def _public_device(self, d: Device) -> dict[str, Any]:
        out = d.to_dict()
        out["state"] = d.public_state()
        out["category_label"] = models.CATEGORY_LABELS.get(d.category, d.category)
        return out

    def list_devices(self) -> dict[str, Any]:
        with self._lock:
            devices = [d for ps in self._platforms.values() for d in ps.devices.values()]
            devices.sort(key=lambda d: (["demo", "ha", "haier", "powerlens"].index(d.platform) if d.platform in ["demo", "ha", "haier", "powerlens"] else 99, d.room or "zz", d.name))
            public = [self._public_device(d) for d in devices]
            by_platform: dict[str, int] = {}
            by_category: dict[str, int] = {}
            power_total = 0.0
            power_sources = 0
            for d in devices:
                by_platform[d.platform] = by_platform.get(d.platform, 0) + 1
                by_category[d.category] = by_category.get(d.category, 0) + 1
                pw = d.state.get("power_w")
                if d.online and isinstance(pw, (int, float)) and "power_w" in d.capabilities:
                    power_total += float(pw)
                    power_sources += 1
            # 重复设备检测（跨平台同名同类）
            groups: dict[tuple[str, str], list[str]] = {}
            for d in devices:
                key = (d.name.replace(" ", "").lower(), d.category)
                groups.setdefault(key, []).append(d.id)
            dups = [ids for ids in groups.values() if len(ids) > 1]
            return {
                "devices": public,
                "duplicates": dups,
                "summary": {
                    "total": len(devices),
                    "online": sum(1 for d in devices if d.online),
                    "by_platform": by_platform,
                    "by_category": {k: {"label": models.CATEGORY_LABELS.get(k, k), "count": v} for k, v in by_category.items()},
                    "power_w_total": round(power_total, 1),
                    "power_sources": power_sources,
                    "platforms_enabled": [pid for pid, ps in self._platforms.items() if ps.enabled],
                },
            }

    def get_device(self, device_id: str) -> Device:
        with self._lock:
            for ps in self._platforms.values():
                if device_id in ps.devices:
                    return ps.devices[device_id]
        raise DeviceNotFound(device_id)

    def execute(self, device_id: str, capability: str, value: Any) -> dict[str, Any]:
        if capability not in models.CAPABILITY_SPECS:
            raise CapabilityError(f"未知能力: {capability}")
        try:
            normalized = validate_value(capability, value)
        except CapabilityError:
            raise
        with self._lock:
            ps = None
            device = None
            for p in self._platforms.values():
                if device_id in p.devices:
                    ps, device = p, p.devices[device_id]
                    break
            if ps is None or device is None:
                raise DeviceNotFound(device_id)
            if not ps.enabled or ps.adapter is None:
                raise AdapterExecutionError("所属平台未启用")
            if capability not in device.capabilities:
                raise CapabilityError(f"设备「{device.name}」不支持能力 {capability}")
            adapter = ps.adapter
        try:
            patch = adapter.execute(device, capability, normalized)
        except CapabilityError:
            raise
        except ValueError as exc:
            raise AdapterExecutionError(str(exc)) from None
        except Exception as exc:  # noqa: BLE001
            raise AdapterExecutionError(f"平台执行失败：{exc}") from None
        with self._lock:
            live = ps.devices.get(device_id)
            if live is not None:
                if isinstance(patch, dict):
                    for k, v in patch.items():
                        if k in live.capabilities:
                            live.state[k] = v
                live.last_seen = time.time()
                result = self._public_device(live)
            else:
                result = device.to_dict()
        self.bus.publish("devices_changed", {"reason": "control", "device": device_id})
        return result