"""PowerLens 桥接适配器：把局域网里运行 PowerLens 的电脑 / 手机节点接入全屋。

兼容 PowerLens v0.1.0 的 LAN 协议：
- UDP 48770 广播信标：{"app": "PowerLens", "node_id", "name", "http_port", "platform", "version"}
- HTTP GET http://<ip>:<port>/api/snapshot → 完整采样（power.total_w / cpu / memory / gpu ...）
"""
from __future__ import annotations

import json
import socket
import time
from typing import Any

from ..core.models import Device
from ._http import HttpConnectionError, HttpError, request_json
from .base import AdapterContext, AdapterMeta, ConfigField, PlatformAdapter
from .registry import register

BEACON_APP = "PowerLens"
DEFAULT_UDP_PORT = 48770


def discover_nodes(udp_port: int = DEFAULT_UDP_PORT, timeout: float = 1.5) -> list[dict[str, Any]]:
    """监听 PowerLens 的 UDP 广播信标，返回去重后的节点列表。失败时返回空列表。"""
    found: dict[str, dict[str, Any]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        sock.bind(("", int(udp_port)))
        sock.settimeout(0.3)
        deadline = time.time() + max(0.1, timeout)
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                payload = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(payload, dict) or payload.get("app") != BEACON_APP:
                continue
            node_id = str(payload.get("node_id") or f"{addr[0]}:{payload.get('http_port')}")
            found[node_id] = {
                "node_id": node_id,
                "name": str(payload.get("name") or "PowerLens 节点"),
                "ip": addr[0],
                "port": int(payload.get("http_port") or 8765),
                "platform": payload.get("platform", ""),
                "version": payload.get("version", ""),
            }
    except OSError:
        return []
    finally:
        sock.close()
    return list(found.values())


def parse_hosts(text: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for part in str(text or "").replace("\n", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            host, _, port_s = part.rpartition(":")
            try:
                port = int(port_s)
            except ValueError:
                continue
        else:
            host, port = part, 8765
        if host:
            out.append((host, port))
    return out


@register
class PowerLensAdapter(PlatformAdapter):
    meta = AdapterMeta(
        id="powerlens",
        name="PowerLens 功耗 / 性能节点",
        vendor="PowerLens（本项目）",
        description="接入同一局域网内运行 PowerLens 的 Windows / macOS / Linux / Android 节点，把实时功耗（power_w）、温度与 CPU/内存/GPU 指标带入全屋总功耗和 3D 场景。",
        transport="local",
        config_fields=[
            ConfigField("hosts", "手动节点地址", "textarea", placeholder="192.168.1.21:8765, 192.168.1.35:8765",
                        help="每行或逗号分隔一个 ip:port；端口为 PowerLens HTTP 端口（默认 8765）"),
            ConfigField("discover", "自动发现（UDP 48770 广播）", "bool", help="监听 PowerLens 的局域网广播信标"),
            ConfigField("udp_port", "发现端口", "number", placeholder="48770"),
            ConfigField("discover_timeout", "发现等待（秒）", "number", placeholder="1.5"),
        ],
        categories=["computer"],
        notes="PowerLens 节点只读遥测，不支持反向控制。",
    )

    def __init__(self, config: dict[str, Any] | None = None, ctx: AdapterContext | None = None) -> None:
        super().__init__(config, ctx)
        self._discovered: dict[str, dict[str, Any]] = {}
        self._last_discover = 0.0
        self._started = False

    def start(self) -> None:
        self._started = True
        self._refresh_discovery()

    def stop(self) -> None:
        self._started = False

    def _refresh_discovery(self) -> None:
        if not self.config.get("discover"):
            self._discovered = {}
            return
        try:
            udp_port = int(self.config.get("udp_port") or DEFAULT_UDP_PORT)
        except (TypeError, ValueError):
            udp_port = DEFAULT_UDP_PORT
        try:
            timeout = float(self.config.get("discover_timeout") or 1.5)
        except (TypeError, ValueError):
            timeout = 1.5
        nodes = discover_nodes(udp_port, min(max(timeout, 0.1), 3.0))
        self._discovered = {n["node_id"]: n for n in nodes}
        self._last_discover = time.time()

    def _targets(self) -> list[tuple[str, int, str]]:
        out: list[tuple[str, int, str]] = []
        seen: set[tuple[str, int]] = set()
        for host, port in parse_hosts(self.config.get("hosts", "")):
            if (host, port) not in seen:
                seen.add((host, port))
                out.append((host, port, ""))
        if self.config.get("discover") and time.time() - self._last_discover > 15:
            # 发现结果不再新鲜时，在 poll 内非阻塞地复用旧结果，由 status_detail 提示
            self._last_discover = time.time()
        for node in self._discovered.values():
            key = (node["ip"], int(node["port"]))
            if key not in seen:
                seen.add(key)
                out.append((node["ip"], int(node["port"]), node["node_id"]))
        return out

    def _local_service(self) -> Any | None:
        svc = (getattr(self.ctx, "services", None) or {}).get("power")
        return svc if svc is not None and getattr(svc, "available", False) else None

    def status_detail(self) -> dict[str, Any]:
        return {"discovered": list(self._discovered.values()), "targets": len(self._targets()),
                "embedded_local": self._local_service() is not None}

    def _map_snapshot(self, snap: dict[str, Any], ip: str, port: int, node_id: str = "") -> Device:
        nid = str(snap.get("node_id") or node_id or f"{ip}:{port}")
        power = snap.get("power") if isinstance(snap.get("power"), dict) else {}
        cpu = snap.get("cpu") if isinstance(snap.get("cpu"), dict) else {}
        mem = snap.get("memory") if isinstance(snap.get("memory"), dict) else {}
        gpu = snap.get("gpu") if isinstance(snap.get("gpu"), dict) else {}
        # PowerLens v0.1.0 的字段名是 network；保留 net 兼容旧测试数据
        net = snap.get("network") if isinstance(snap.get("network"), dict) else (snap.get("net") if isinstance(snap.get("net"), dict) else {})
        host = snap.get("host") if isinstance(snap.get("host"), dict) else {}
        total_w = power.get("total_w")
        try:
            total_w = round(float(total_w), 2) if total_w is not None else 0.0
        except (TypeError, ValueError):
            total_w = 0.0
        state: dict[str, Any] = {"power_w": total_w}
        caps = ["power_w"]
        temp_c = cpu.get("temp_c")
        if isinstance(temp_c, (int, float)):
            state["temperature"] = round(float(temp_c), 1)
            caps.append("temperature")
        return Device(
            id=f"powerlens:{nid}",
            platform="powerlens",
            native_id=nid,
            name=str(snap.get("hostname") or snap.get("name") or host.get("name") or f"PowerLens @ {ip}"),
            category="computer",
            room=None,
            manufacturer="PowerLens",
            model=str(snap.get("platform_label") or snap.get("platform") or host.get("platform") or ""),
            capabilities=caps,
            state=state,
            online=True,
            source="local",
            last_seen=time.time(),
            vendor_extras={
                "ip": ip,
                "port": port,
                "cpu_percent": cpu.get("percent"),
                "mem_percent": mem.get("percent"),
                "gpu_percent": gpu.get("util_percent") if isinstance(gpu, dict) else None,
                "net_down_mbps": net.get("down_mbps") if isinstance(net, dict) else None,
                "net_up_mbps": net.get("up_mbps") if isinstance(net, dict) else None,
                "power_fidelity": power.get("mode") or power.get("fidelity") or power.get("source"),
            },
        )

    def _local_devices(self) -> list[Device]:
        """内嵌 PowerLens：把本机作为 0 号节点返回（未启用内嵌服务时为空）。"""
        svc = self._local_service()
        if svc is None:
            return []
        snap, meta = svc.local_device_snapshot()
        if not isinstance(snap, dict):
            return []
        ip = str(meta.get("ip") or "127.0.0.1")
        port = int(meta.get("port") or 0)
        node_id = str(meta.get("node_id") or "local")
        dev = self._map_snapshot(snap, ip, port, node_id)
        dev.name = f"本机电脑 · {meta.get('name') or dev.name}"
        dev.vendor_extras = dict(dev.vendor_extras or {})
        dev.vendor_extras["embedded"] = True
        return [dev]

    def poll(self) -> list[Device]:
        targets = self._targets()
        local = self._local_devices()
        if not targets:
            return local
        devices: list[Device] = list(local)
        errors: list[str] = []
        for ip, port, node_id in targets:
            try:
                snap = request_json("GET", f"http://{ip}:{port}/api/snapshot", timeout=3.0)
                if not isinstance(snap, dict):
                    errors.append(f"{ip}:{port} 返回格式异常")
                    continue
                devices.append(self._map_snapshot(snap, ip, port, node_id))
            except (HttpConnectionError, HttpError, ValueError) as exc:
                errors.append(f"{ip}:{port}: {exc}")
        if not devices and errors:
            raise RuntimeError("无法连接任何 PowerLens 节点（" + "; ".join(errors[:2]) + "）")
        return devices

    def execute(self, device: Device, capability: str, value: Any) -> dict[str, Any]:
        raise ValueError("PowerLens 节点仅提供功耗 / 性能遥测，不支持控制")

    def test(self) -> tuple[bool, str]:
        try:
            self.start()
            devices = self.poll()
            if not devices:
                return False, "配置已生效，但当前未发现 PowerLens 节点（检查 hosts 或广播/UDP 48770）"
            total = sum(float(d.state.get("power_w") or 0) for d in devices)
            local_note = "（含本机内嵌节点）" if any((d.vendor_extras or {}).get("embedded") for d in devices) else ""
            return True, f"已连接 {len(devices)} 个节点{local_note}，合计 {total:.1f} W"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
        finally:
            self.stop()