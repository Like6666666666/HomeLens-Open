"""局域网功耗上传同步（PowerSyncManager）。

解决的问题：
- 已有 LanManager 是「UDP 发现 + 主动拉取 /api/snapshot」，但 Android APK 的 HTTP 服务只监听
  127.0.0.1，无法被电脑端拉取；部分跨网段 / 防火墙环境也不允许入站连接。
- 本模块提供「上传端 → 接收端」的推送同步：发送端定时把本机功耗 / 电池 / 亮屏 / 今日耗电快照
  POST 到 HomeLens 的 /api/powerlens/sync/upload，接收端合并进局域网设备表、总功耗、手机功耗汇总，
  并触发大肥鱼状态（例如手机亮屏 → 玩手机）。

只依赖标准库（psutil 用于获取本机 IP / 网卡，已有依赖）：
- 目标配置持久化到 <data>/powerlens/sync.json；
- 接收到的设备数据由 LanManager 持久化到 <data>/powerlens/sync_received.json；
- 支持手动添加目标、自动检测同网段 HomeLens 主机、立即上传、定时自动上传。
"""
from __future__ import annotations

import ipaddress
import json
import math
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

import psutil

from . import config, platforms as pf
from .lan import BEACON_APP, SYNC_SCHEMA, _fetch_json, _local_ip, parse_spec

SYNC_DEFAULT_PORT = 8765  # HomeLens 默认 HTTP 端口（不是独立 PowerLens 的 8770）
SYNC_MIN_INTERVAL = 1.0
SYNC_MAX_INTERVAL = 300.0
SYNC_MAX_TARGETS = 16
SYNC_POST_TIMEOUT = 3.0
SYNC_UPLOAD_PATH = "/api/powerlens/sync/upload"

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 局域网直连，绕过系统代理


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def _is_loopback(host: str | None) -> bool:
    h = str(host or "").strip().lower()
    return h in ("", "127.0.0.1", "localhost", "::1")


def _auto_cidr(ip: str) -> str:
    """按本机出口 IP 的网卡掩码推断局域网网段；/24 以上超大网段收窄为 /24。"""
    try:
        addrs = psutil.net_if_addrs()
    except (OSError, AttributeError):
        addrs = {}
    for group in addrs.values():
        for ad in group:
            if ad.family == socket.AF_INET and ad.address == ip and ad.netmask:
                try:
                    net = ipaddress.ip_network(f"{ip}/{ad.netmask}", strict=False)
                except ValueError:
                    continue
                if net.version == 4 and net.num_addresses <= 1024:
                    return str(net)
                break
    return f"{ip.rsplit('.', 1)[0]}.0/24"


class PowerSyncManager:
    def __init__(
        self,
        collector,
        lan,
        *,
        state_dir: str,
        http_port_getter: Callable[[], int] | None = None,
    ) -> None:
        self.collector = collector
        self.lan = lan
        self._state_dir = state_dir
        self._http_port_getter = http_port_getter or (lambda: int(getattr(lan, "http_port", 0) or 0))
        self._config_path = os.path.join(state_dir, "sync.json")
        self._lock = threading.RLock()
        self._push_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._bind_host: str = "127.0.0.1"
        self._config: dict[str, Any] = {"targets": [], "auto": False, "interval": 5.0, "last_push": None}
        self._push_count = 0
        self._attempt_count = 0
        self._receive_total = 0
        self._last_receive: dict[str, Any] | None = None
        self._load()

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._auto_loop, name="powerlens-sync-push", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None:
            t.join(timeout=1.2)

    def set_bind_host(self, host: str | None) -> None:
        with self._lock:
            self._bind_host = str(host or "127.0.0.1")

    # ------------------------------------------------------------------ 持久化
    def _load(self) -> None:
        try:
            with open(self._config_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh) or {}
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        targets: list[dict[str, Any]] = []
        for item in raw.get("targets") or []:
            if isinstance(item, dict):
                parsed = self._clean_target(item.get("host"), item.get("port"), item.get("name"))
            elif isinstance(item, str):
                hit = parse_spec(item, SYNC_DEFAULT_PORT)
                parsed = self._clean_target(hit[0], hit[1], None) if hit else None
            else:
                parsed = None
            if parsed and not any(t["host"] == parsed["host"] and t["port"] == parsed["port"] for t in targets):
                targets.append(parsed)
            if len(targets) >= SYNC_MAX_TARGETS:
                break
        try:
            interval = _clamp(float(raw.get("interval", 5.0)), SYNC_MIN_INTERVAL, SYNC_MAX_INTERVAL)
        except (TypeError, ValueError):
            interval = 5.0
        with self._lock:
            self._config = {
                "targets": targets,
                "auto": bool(raw.get("auto", False)),
                "interval": interval,
                "last_push": raw.get("last_push") if isinstance(raw.get("last_push"), dict) else None,
            }

    def _save(self) -> None:
        with self._lock:
            payload = {
                "targets": [{"host": t["host"], "port": t["port"], "name": t.get("name") or ""} for t in self._config["targets"]],
                "auto": bool(self._config["auto"]),
                "interval": float(self._config["interval"]),
                "last_push": self._config.get("last_push"),
            }
        try:
            os.makedirs(os.path.dirname(self._config_path), exist_ok=True)
            tmp = self._config_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self._config_path)
        except OSError:
            pass

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _clean_target(host: Any, port: Any, name: Any = None) -> dict[str, Any] | None:
        h = str(host or "").strip()
        try:
            p = int(port or SYNC_DEFAULT_PORT)
        except (TypeError, ValueError):
            return None
        if not h or len(h) > 253 or not (1 <= p <= 65535):
            return None
        # 简单主机名校验（与 lan._HOST_RE 一致，避免把任意文本写成目标）
        import re
        if not re.match(r"^[A-Za-z0-9_.\-]{1,253}$", h):
            return None
        return {"host": h, "port": p, "name": str(name or "").strip()[:48]}

    def _own_http_port(self) -> int:
        try:
            return int(self._http_port_getter() or 0)
        except (TypeError, ValueError):
            return 0

    def _local_ip(self) -> str:
        return getattr(self.lan, "local_ip", None) or _local_ip()

    def _is_self_target(self, host: str, port: int) -> bool:
        own_port = self._own_http_port()
        if not own_port or int(port) != own_port:
            return False
        h = host.strip().lower()
        return h in ("127.0.0.1", "localhost", "::1", "0.0.0.0", self._local_ip().lower())

    @staticmethod
    def _target_public(t: dict[str, Any]) -> dict[str, Any]:
        return {
            "host": t["host"], "port": t["port"], "name": t.get("name") or "",
            "address": f"{t['host']}:{t['port']}",
            "url": f"http://{t['host']}:{t['port']}{SYNC_UPLOAD_PATH}",
        }

    def _receive_public(self) -> dict[str, Any]:
        port = self._own_http_port()
        ip = self._local_ip()
        with self._lock:
            bind_host = self._bind_host
        local_only = bind_host.strip().lower() in ("", "127.0.0.1", "localhost", "::1")
        reachable = (not local_only) and port > 0 and not ip.startswith("127.")
        lan_url = f"http://{ip}:{port}{SYNC_UPLOAD_PATH}" if port else ""
        local_url = f"http://127.0.0.1:{port}{SYNC_UPLOAD_PATH}" if port else ""
        if reachable:
            hint = "局域网可访问：把上面的地址填到另一台设备的「上传目标」，或直接点「检测局域网」自动发现本机。"
        elif port and local_only:
            hint = ("当前服务仅监听 127.0.0.1（APK 本机模式 / 默认启动），其他设备无法把数据上传到本机。"
                    "本机可作为上传端同步到电脑端；电脑端请用 `python -m homelens serve --host 0.0.0.0` 启动后再接收。")
        elif port and ip.startswith("127."):
            hint = "未获取到局域网 IP（当前只有回环地址）；请确认设备已连接 Wi-Fi / 局域网后重新检测。"
        else:
            hint = "同步端口尚未就绪。"
        return {
            "url": lan_url if reachable else local_url,
            "lan_url": lan_url,
            "local_url": local_url,
            "reachable": bool(reachable),
            "bind_host": bind_host,
            "local_ip": ip,
            "port": port,
            "hint": hint,
        }

    # ------------------------------------------------------------------ 配置
    def public_state(self) -> dict[str, Any]:
        synced = self.lan.pushed_devices() if hasattr(self.lan, "pushed_devices") else []
        with self._lock:
            targets = [self._target_public(t) for t in self._config["targets"]]
            last_push = self._config.get("last_push")
            auto = bool(self._config["auto"])
            interval = float(self._config["interval"])
            push_count = self._push_count
            attempt_count = self._attempt_count
            last_receive = self._last_receive
            receive_total = self._receive_total
        if last_receive is None and synced:
            latest = max(synced, key=lambda d: d.get("last_ok") or 0)
            last_receive = {
                "ts": int((latest.get("last_ok") or 0) * 1000), "node_id": latest.get("node_id"),
                "name": latest.get("name"), "ip": latest.get("ip"), "power_w": latest.get("power_w"),
            }
        return {
            "available": True,
            "schema": SYNC_SCHEMA,
            "targets": targets,
            "auto": auto,
            "interval": interval,
            "min_interval": SYNC_MIN_INTERVAL,
            "max_interval": SYNC_MAX_INTERVAL,
            "last_push": last_push,
            "push_count": push_count,
            "attempt_count": attempt_count,
            "receive": self._receive_public(),
            "received_count": len(synced),
            "synced_devices": synced,
            "last_receive": last_receive,
            "receive_total": receive_total,
        }

    def set_config(self, *, auto: Any = None, interval: Any = None) -> dict[str, Any]:
        with self._lock:
            if auto is not None:
                self._config["auto"] = bool(auto)
            if interval is not None:
                try:
                    value = float(interval)
                except (TypeError, ValueError):
                    raise ValueError("同步间隔必须是数字（秒）") from None
                if not math.isfinite(value):
                    raise ValueError("同步间隔无效")
                self._config["interval"] = _clamp(value, SYNC_MIN_INTERVAL, SYNC_MAX_INTERVAL)
        self._save()
        self._wake.set()
        return self.public_state()

    def add_target(self, spec: str | None = None, *, host: str | None = None, port: Any = None,
                   name: str | None = None) -> dict[str, Any]:
        raw_host = host
        raw_port = port
        if spec:
            parsed = parse_spec(str(spec), SYNC_DEFAULT_PORT)
            if not parsed:
                return {"ok": False, "error": "地址格式应为 192.168.1.10 或 192.168.1.10:8765"}
            raw_host, raw_port = parsed
        cleaned = self._clean_target(raw_host, raw_port if raw_port not in (None, "") else SYNC_DEFAULT_PORT, name)
        if not cleaned:
            return {"ok": False, "error": "目标主机或端口无效（示例：192.168.1.10:8765）"}
        if self._is_self_target(cleaned["host"], cleaned["port"]):
            return {"ok": False, "error": "不能把本机自身设为同步目标"}
        with self._lock:
            for t in self._config["targets"]:
                if t["host"] == cleaned["host"] and t["port"] == cleaned["port"]:
                    if cleaned["name"]:
                        t["name"] = cleaned["name"]
                    self._save()
                    return {"ok": True, "target": self._target_public(t), "existing": True, "sync": self.public_state()}
            if len(self._config["targets"]) >= SYNC_MAX_TARGETS:
                return {"ok": False, "error": f"同步目标最多 {SYNC_MAX_TARGETS} 个"}
            self._config["targets"].append(cleaned)
        self._save()
        self._wake.set()
        return {"ok": True, "target": self._target_public(cleaned), "existing": False, "sync": self.public_state()}

    def remove_target(self, *, host: str | None = None, port: Any = None, address: str | None = None) -> dict[str, Any]:
        if address:
            parsed = parse_spec(str(address), SYNC_DEFAULT_PORT)
            if parsed:
                host, port = parsed
        if not host:
            return {"ok": False, "error": "缺少目标地址"}
        try:
            port_i = int(port or SYNC_DEFAULT_PORT)
        except (TypeError, ValueError):
            return {"ok": False, "error": "端口无效"}
        with self._lock:
            before = len(self._config["targets"])
            self._config["targets"] = [t for t in self._config["targets"] if not (t["host"] == host and t["port"] == port_i)]
            removed = len(self._config["targets"]) != before
        if removed:
            self._save()
            self._wake.set()
        return {"ok": removed, "error": None if removed else "同步目标不存在", "sync": self.public_state()}

    # ------------------------------------------------------------------ 上传
    def build_payload(self) -> dict[str, Any] | None:
        snap = self.collector.latest if self.collector is not None else None
        if not isinstance(snap, dict):
            return None
        with self._lock:
            interval = float(self._config["interval"])
        ttl = int(_clamp(interval * 3.0, 15.0, 3600.0))
        lan = self.lan
        return {
            "schema": SYNC_SCHEMA,
            "node_id": getattr(lan, "node_id", None) or "unknown",
            "name": getattr(lan, "node_name", None) or socket.gethostname() or "HomeLens",
            "ip": self._local_ip(),
            "http_port": self._own_http_port(),
            "platform": pf.current(),
            "platform_label": pf.label(),
            "version": config.VERSION,
            "sent_at": int(time.time() * 1000),
            "ttl_sec": ttl,
            "snapshot": snap,
        }

    @staticmethod
    def _post_json(url: str, payload: dict[str, Any], timeout: float = SYNC_POST_TIMEOUT) -> tuple[int, dict | None, str | None, int]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method="POST",
            headers={"Content-Type": "application/json", "X-HomeLens-Sync": SYNC_SCHEMA},
        )
        started = time.monotonic()
        try:
            with _OPENER.open(req, timeout=timeout) as resp:
                raw = resp.read()
                status = int(getattr(resp, "status", 200) or 200)
            try:
                obj = json.loads(raw.decode("utf-8", "ignore"))
            except ValueError:
                obj = None
            return status, obj if isinstance(obj, dict) else None, None, int((time.monotonic() - started) * 1000)
        except urllib.error.HTTPError as exc:
            body = None
            try:
                body = json.loads(exc.read().decode("utf-8", "ignore"))
            except Exception:  # noqa: BLE001
                pass
            err = (body.get("error") if isinstance(body, dict) else None) or f"HTTP {exc.code}"
            return int(exc.code), body if isinstance(body, dict) else None, err, int((time.monotonic() - started) * 1000)
        except (urllib.error.URLError, socket.timeout, TimeoutError):
            return 0, None, "连接超时或无响应", int((time.monotonic() - started) * 1000)
        except OSError as exc:
            return 0, None, type(exc).__name__, int((time.monotonic() - started) * 1000)

    def push_now(self, address: str | None = None) -> dict[str, Any]:
        with self._push_lock:
            with self._lock:
                targets = [dict(t) for t in self._config["targets"]]
            single = None
            if address:
                parsed = parse_spec(str(address), SYNC_DEFAULT_PORT)
                if not parsed:
                    return {"ok": False, "error": "目标地址格式无效", "results": [], "sync": self.public_state()}
                single = parsed
                targets = [t for t in targets if t["host"] == parsed[0] and t["port"] == parsed[1]]
                if not targets:
                    return {"ok": False, "error": "该地址不在同步目标列表中，请先添加", "results": [], "sync": self.public_state()}
            if not targets:
                return {"ok": False, "error": "还没有配置同步目标", "results": [], "sync": self.public_state()}
            payload = self.build_payload()
            if payload is None:
                return {"ok": False, "error": "本机功耗采样尚未就绪，请稍后再试", "results": [], "sync": self.public_state()}
            results: list[dict[str, Any]] = []
            for t in targets:
                url = f"http://{t['host']}:{t['port']}{SYNC_UPLOAD_PATH}"
                status, body, err, latency = self._post_json(url, payload)
                ok = bool(status == 200 and isinstance(body, dict) and body.get("ok"))
                if not ok and not err:
                    err = "接收端返回异常"
                item: dict[str, Any] = {
                    "host": t["host"], "port": t["port"], "name": t.get("name") or f"{t['host']}:{t['port']}",
                    "url": url, "ok": ok, "status": status, "error": err, "latency_ms": latency,
                }
                if ok and isinstance(body, dict):
                    item["remote_name"] = body.get("name")
                    item["remote_node_id"] = body.get("node_id")
                    item["received_at"] = body.get("received_at")
                results.append(item)
            ok_count = sum(1 for r in results if r["ok"])
            now_ms = int(time.time() * 1000)
            last_push = {
                "ts": now_ms, "ok": ok_count == len(results), "pushed": ok_count,
                "total": len(results), "results": results,
            }
            with self._lock:
                self._push_count += ok_count
                self._attempt_count += len(results)
                self._config["last_push"] = last_push
            self._save()
            first_err = next((r["error"] for r in results if not r["ok"] and r.get("error")), None)
            return {
                "ok": ok_count == len(results),
                "pushed": ok_count,
                "total": len(results),
                "partial": 0 < ok_count < len(results),
                "results": results,
                "error": None if ok_count == len(results) else (first_err or "部分目标上传失败"),
                "single": single is not None,
                "sync": self.public_state(),
            }

    def _auto_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                auto = bool(self._config["auto"])
                interval = float(self._config["interval"])
                has_targets = bool(self._config["targets"])
            timeout = interval if (auto and has_targets) else 0.5
            self._wake.wait(timeout)
            if self._stop.is_set():
                break
            if self._wake.is_set():
                self._wake.clear()
                continue
            if not auto or not has_targets:
                continue
            try:
                self.push_now()
            except Exception:  # noqa: BLE001 - 自动同步线程绝不退出
                pass

    # ------------------------------------------------------------------ 接收（由 LanManager 落库）
    def note_receive(self, result: dict[str, Any]) -> None:
        with self._lock:
            self._receive_total += 1
            self._last_receive = {
                "ts": result.get("received_at") or int(time.time() * 1000),
                "node_id": result.get("node_id"), "name": result.get("name"),
                "ip": result.get("ip"), "power_w": result.get("power_w"),
            }

    # ------------------------------------------------------------------ 局域网发现
    def _probe_info(self, ip: str, port: int) -> dict[str, Any] | None:
        for path in ("/api/powerlens/info", "/api/info"):
            info, _ = _fetch_json(f"http://{ip}:{port}{path}", 1.0)
            if isinstance(info, dict) and info.get("app") in (BEACON_APP, config.APP_NAME):
                return info
        return None

    def discover(self, cidr: str | None = None, port: Any = None, max_hosts: int = 1024) -> dict[str, Any]:
        own_port = self._own_http_port()
        with self._lock:
            bind = self._bind_host
        if port in (None, ""):
            port_i = own_port if (own_port and not _is_loopback(bind)) else SYNC_DEFAULT_PORT
        else:
            try:
                port_i = int(port)
            except (TypeError, ValueError):
                return {"ok": False, "error": "端口无效"}
        if not (1 <= port_i <= 65535):
            return {"ok": False, "error": "端口无效"}
        cidr_raw = (cidr or "").strip()
        if not cidr_raw:
            cidr_raw = _auto_cidr(self._local_ip())
        try:
            net = ipaddress.ip_network(cidr_raw, strict=False)
        except ValueError:
            return {"ok": False, "error": "网段格式无效，例如 192.168.1.0/24"}
        if net.version != 4:
            return {"ok": False, "error": "目前只支持 IPv4 网段"}
        usable = max(net.num_addresses - 2, 1) if net.prefixlen < 31 else net.num_addresses
        if usable > max_hosts:
            return {"ok": False, "error": f"网段过大（{usable} 个地址），最多 {max_hosts} 个"}
        hosts = [str(h) for h in net.hosts()] or [str(net.network_address)]

        def probe(ip: str) -> dict[str, Any] | None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(0.25)
            try:
                if sock.connect_ex((ip, port_i)) != 0:
                    return None
            except OSError:
                return None
            finally:
                sock.close()
            info = self._probe_info(ip, port_i)
            if not info:
                return None
            return info

        candidates: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=64) as pool:
            futures = {pool.submit(probe, ip): ip for ip in hosts}
            for fut in as_completed(futures):
                ip = futures[fut]
                try:
                    info = fut.result()
                except Exception:  # noqa: BLE001
                    info = None
                if not info:
                    continue
                node_id = str(info.get("node_id") or "")
                if node_id and node_id == getattr(self.lan, "node_id", None):
                    continue  # 本机自身（换端口 / 回环地址访问）
                cand = {
                    "ip": ip, "port": port_i, "address": f"{ip}:{port_i}",
                    "name": str(info.get("name") or ip), "node_id": node_id or None,
                    "platform": info.get("platform"), "platform_label": info.get("platform_label") or info.get("platform") or "未知",
                    "home_app": info.get("home_app") or "HomeLens",
                    "version": info.get("version"),
                    "sync_enabled": bool(info.get("sync_enabled")),
                    "url": f"http://{ip}:{port_i}",
                }
                candidates[cand["address"]] = cand

        # 把 UDP 信标 / 手动添加已发现的节点也纳入候选（可能在其它网段或扫描范围之外）
        with self.lan._lock:
            peers = list(self.lan._peers.values())
        for entry in peers[:16]:
            if entry.get("pushed"):
                continue
            addr = f"{entry['ip']}:{entry['port']}"
            if addr in candidates or int(entry["port"]) != port_i:
                continue
            if entry.get("node_id") and entry.get("node_id") == getattr(self.lan, "node_id", None):
                continue
            info = self._probe_info(entry["ip"], port_i)
            if not info:
                continue
            node_id = str(info.get("node_id") or entry.get("node_id") or "")
            if node_id and node_id == getattr(self.lan, "node_id", None):
                continue
            candidates[addr] = {
                "ip": entry["ip"], "port": port_i, "address": addr,
                "name": str(info.get("name") or entry.get("name") or entry["ip"]),
                "node_id": node_id or None,
                "platform": info.get("platform") or entry.get("platform"),
                "platform_label": info.get("platform_label") or entry.get("platform_label") or "未知",
                "home_app": info.get("home_app") or "HomeLens",
                "version": info.get("version") or entry.get("version"),
                "sync_enabled": bool(info.get("sync_enabled")),
                "url": f"http://{entry['ip']}:{port_i}",
                "known_peer": True,
            }

        with self._lock:
            target_addrs = {f"{t['host']}:{t['port']}" for t in self._config["targets"]}
        items = []
        for cand in candidates.values():
            cand["already_target"] = cand["address"] in target_addrs
            items.append(cand)
        items.sort(key=lambda c: (0 if c["sync_enabled"] else 1, c["name"].lower(), c["address"]))
        return {
            "ok": True, "cidr": str(net), "port": port_i, "scanned": len(hosts),
            "found": len(items), "candidates": items,
        }