"""PowerService：把 PowerLens 采集内核 + 局域网聚合封装成 HomeLens 内的常驻服务。

职责：
- 在 HomeLens 进程内以固定节拍采样本机功耗 / CPU / 内存 / 磁盘 / 网络 / GPU / 温度 / 进程；
- 复用 PowerLens 的 UDP 广播发现 + 主动拉取，聚合局域网内其它 PowerLens 节点（含独立运行的旧版 PowerLens）；
- 给 server.py 的 /api/powerlens/* 路由与「功耗 / 性能」页签提供数据；
- 给 PowerLens 适配器提供本机内嵌节点，让用户可在「接入中心」把本机并入全屋设备与总功耗；
- 作为 PowerLens 节点对外提供兼容的 /api/snapshot、/api/info（见 server.py 别名），
  独立 PowerLens 也能发现并读取本内嵌节点。

psutil 缺失时整体降级为 available=False（给出中文提示），绝不影响 HomeLens 其它模块。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

_INIT_LOCK = threading.Lock()


class PowerService:
    def __init__(
        self,
        state_dir: str | os.PathLike[str],
        *,
        http_port: int = 0,
        interval: float = 1.0,
        lan: bool = True,
        udp_port: int | None = None,
        node_name: str | None = None,
        tdp_override: float | None = None,
    ) -> None:
        self.state_dir = str(Path(state_dir).expanduser())
        os.makedirs(self.state_dir, exist_ok=True)
        self.available = True
        self.error = ""
        self.collector = None
        self.lan = None
        self.sync = None
        self.sync_error = ""
        self._config = None
        self._started = False
        self._start_lock = threading.Lock()
        self._sample_lock = threading.Lock()
        self._http_port = int(http_port or 0)
        self._want_lan = bool(lan)
        self._udp_port = udp_port
        self._node_name = node_name
        self._interval = interval
        self._tdp_override = tdp_override
        try:
            from . import config  # noqa: F401
            from .collector import Collector
            from .lan import LanManager
            from .sync import PowerSyncManager
        except Exception as exc:  # noqa: BLE001 - 典型是没装 psutil
            self.available = False
            self.error = f"内置 PowerLens 不可用：{type(exc).__name__}: {exc}（需要 psutil：pip install psutil）"
            return

        try:
            with _INIT_LOCK:
                config.set_state_dir(self.state_dir)
                if tdp_override is not None:
                    config.TDP_OVERRIDE = float(tdp_override)
                self._config = config
                self._interval = min(max(float(interval), config.MIN_INTERVAL), config.MAX_INTERVAL)
                self.collector = Collector(interval=self._interval, history=config.HISTORY_POINTS)
                self.lan = LanManager(
                    self.collector,
                    http_port=self._http_port or 8765,
                    node_name=node_name,
                    udp_port=int(udp_port or config.LAN_PORT),
                    enabled=self._want_lan,
                )
                try:
                    self.sync = PowerSyncManager(
                        self.collector, self.lan,
                        state_dir=self.state_dir,
                        http_port_getter=lambda: self._http_port,
                    )
                except Exception as exc:  # noqa: BLE001 - 同步功能异常不能拖垮功耗监测
                    self.sync = None
                    self.sync_error = f"局域网同步初始化失败：{type(exc).__name__}: {exc}"
        except Exception as exc:  # noqa: BLE001
            self.available = False
            self.error = f"内置 PowerLens 初始化失败：{type(exc).__name__}: {exc}"
            self.collector = None
            self.lan = None
            self.sync = None

    # ------------------------------------------------------------------ 生命周期
    def start(self, http_port: int | None = None, bind_host: str | None = None) -> None:
        if not self.available or self.collector is None:
            return
        with self._start_lock:
            if http_port:
                self._http_port = int(http_port)
                if self.lan is not None:
                    self.lan.http_port = self._http_port
            if bind_host and self.sync is not None:
                self.sync.set_bind_host(bind_host)
            if self._started:
                return
            self._started = True
            self.collector.start()
            if self.lan is not None and self._want_lan:
                self.lan.start()
            if self.sync is not None:
                self.sync.start()

    def stop(self) -> None:
        with self._start_lock:
            self._started = False
        if self.sync is not None:
            try:
                self.sync.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.collector is not None:
            try:
                self.collector.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.lan is not None:
            try:
                self.lan.stop()
            except Exception:  # noqa: BLE001
                pass

    @property
    def started(self) -> bool:
        return self._started

    @property
    def http_port(self) -> int:
        return self._http_port

    @property
    def node_id(self) -> str | None:
        return getattr(self.lan, "node_id", None)

    @property
    def node_name(self) -> str | None:
        return getattr(self.lan, "node_name", None)

    def wait_ready(self, timeout: float = 3.0) -> bool:
        if not self.available or self.collector is None:
            return False
        if self.collector.latest is not None:
            return True
        deadline = time.time() + max(0.0, timeout)
        while time.time() < deadline:
            if self.collector.latest is not None:
                return True
            if self._started:
                time.sleep(0.05)
                continue
            # 未启动后台线程（例如测试或 auto_start=False）：同步采一帧
            with self._sample_lock:
                if self.collector.latest is None:
                    try:
                        self.collector.sample_once()
                    except Exception as exc:  # noqa: BLE001
                        self.error = f"采样失败：{type(exc).__name__}: {exc}"
                        return False
            return self.collector.latest is not None
        return self.collector.latest is not None

    # ------------------------------------------------------------------ 数据接口
    def snapshot(self, timeout: float = 3.0) -> dict[str, Any]:
        if not self.wait_ready(timeout):
            return {"error": "unavailable", "hint": self.error or "PowerLens 首帧尚未就绪"}
        return self.collector.latest  # type: ignore[union-attr]

    def history(self, limit: int = 0) -> dict[str, Any]:
        if not self.available or self.collector is None:
            return {"count": 0, "interval": self._interval, "points": []}
        points = list(self.collector.history)
        if limit and limit > 0:
            points = points[-limit:]
        return {"count": len(points), "interval": self.collector.interval, "points": points}

    def info(self) -> dict[str, Any]:
        if not self.available or self.collector is None:
            return {
                "available": False, "embedded": True, "app": "PowerLens", "error": self.error,
                "interval": self._interval, "samples": 0, "lan_enabled": False,
            }
        from . import config, platforms as pf

        caps = pf.capabilities()
        lan = self.lan
        caps.update(
            available=True,
            embedded=True,
            home_app="HomeLens",
            app=config.APP_NAME,
            version=config.VERSION,
            interval=self.collector.interval,
            samples=self.collector.sample_count,
            price=config.ELECTRICITY_PRICE,
            tdp_override=config.TDP_OVERRIDE,
            node_id=lan.node_id if lan else None,
            name=lan.node_name if lan else None,
            lan_enabled=bool(lan and lan.enabled),
            lan_port=lan.udp_port if lan else None,
            lan_ip=lan.local_ip if lan else None,
            http_port=self._http_port,
            sync_enabled=bool(self.sync is not None),
            sync_endpoint="/api/powerlens/sync/upload" if self.sync is not None else None,
            sync_error=self.sync_error or None,
        )
        return caps

    def cluster(self) -> dict[str, Any]:
        if self.lan is None:
            return {"enabled": False, "summary": {}, "devices": [], "history": [], "peers": []}
        try:
            data = self.lan.cluster()
            if self.sync is not None:
                data["sync"] = self.sync.public_state()
            else:
                data["sync"] = {"available": False, "error": self.sync_error or "同步模块未启用"}
            return data
        except Exception as exc:  # noqa: BLE001
            return {"enabled": False, "error": f"局域网聚合异常：{exc}", "summary": {}, "devices": [], "history": [], "peers": []}

    # ------------------------------------------------------------------ 配置与局域网
    def set_interval(self, value: Any) -> float:
        if self.collector is None:
            raise ValueError("PowerLens 不可用")
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise ValueError("interval 无效") from None
        return float(self.collector.set_interval(num))

    def add_peer(self, address: str | None = None, host: str | None = None, port: Any = None) -> dict[str, Any]:
        if self.lan is None:
            return {"ok": False, "error": "局域网功能未初始化"}
        if address:
            return self.lan.add_manual_spec(str(address))
        try:
            port_i = int(port) if port not in (None, "") else None
        except (TypeError, ValueError):
            return {"ok": False, "error": "端口无效"}
        return self.lan.add_manual(str(host or ""), port_i)

    def remove_peer(self, key: str | None = None, host: str | None = None, port: Any = None) -> bool:
        if self.lan is None:
            return False
        try:
            port_i = int(port) if port not in (None, "") else None
        except (TypeError, ValueError):
            port_i = None
        return bool(self.lan.remove_manual(key=key, host=host, port=port_i))

    def scan(self, cidr: str, port: Any = None) -> dict[str, Any]:
        if self.lan is None:
            return {"ok": False, "error": "局域网功能未初始化"}
        port_i = None
        if port not in (None, ""):
            try:
                port_i = int(port)
            except (TypeError, ValueError):
                return {"ok": False, "error": "端口无效"}
        return self.lan.scan(str(cidr or ""), port_i)

    # ------------------------------------------------------------------ 上传同步（push）
    def _sync_ok(self) -> dict[str, Any] | None:
        if self.sync is None:
            return {"ok": False, "error": self.sync_error or "局域网上传同步未初始化"}
        return None

    def sync_state(self) -> dict[str, Any]:
        err = self._sync_ok()
        if err:
            return err
        state = self.sync.public_state()
        state["ok"] = True
        return state

    def sync_set_config(self, body: dict[str, Any]) -> dict[str, Any]:
        err = self._sync_ok()
        if err:
            return err
        try:
            state = self.sync.set_config(auto=body.get("auto"), interval=body.get("interval"))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "sync": state}

    def sync_add_target(self, body: dict[str, Any]) -> dict[str, Any]:
        err = self._sync_ok()
        if err:
            return err
        address = body.get("address") or body.get("spec")
        if address:
            result = self.sync.add_target(str(address), name=body.get("name"))
        else:
            result = self.sync.add_target(host=body.get("host"), port=body.get("port"), name=body.get("name"))
        return result

    def sync_remove_target(self, body: dict[str, Any]) -> dict[str, Any]:
        err = self._sync_ok()
        if err:
            return err
        return self.sync.remove_target(host=body.get("host"), port=body.get("port"), address=body.get("address"))

    def sync_push(self, body: dict[str, Any] | None = None) -> dict[str, Any]:
        err = self._sync_ok()
        if err:
            return err
        address = None
        if body:
            if body.get("address"):
                address = str(body.get("address"))
            elif body.get("host"):
                port = body.get("port") or 8765
                address = f"{body.get('host')}:{port}"
        self.wait_ready(1.5)
        return self.sync.push_now(address=address)

    def sync_ingest(self, payload: dict[str, Any], remote_ip: str | None = None) -> dict[str, Any]:
        err = self._sync_ok()
        if err:
            return err
        if self.lan is None:
            return {"ok": False, "error": "局域网功能未初始化"}
        result = self.lan.ingest_pushed(payload, remote_ip)
        if result.get("ok"):
            self.sync.note_receive(result)
        return result

    def sync_discover(self, body: dict[str, Any] | None = None) -> dict[str, Any]:
        err = self._sync_ok()
        if err:
            return err
        body = body or {}
        return self.sync.discover(body.get("cidr"), body.get("port"))

    # ------------------------------------------------------------------ 供适配器 / 总览使用
    def local_device_snapshot(self) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """返回 (本机 PowerLens snapshot, 节点元信息)；不可用或缺采样时 snapshot 为 None。"""
        meta = {"node_id": self.node_id, "name": self.node_name, "ip": (self.lan.local_ip if self.lan else "127.0.0.1"),
                "port": self._http_port, "platform": None, "platform_label": None}
        if not self.available or self.collector is None:
            return None, meta
        if self.collector.latest is None:
            self.wait_ready(0.6)
        return self.collector.latest, meta