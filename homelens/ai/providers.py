"""3D AI 服务配置管理：内置生成器 + 任意 MCP Server（Mock / 自定义）。"""
from __future__ import annotations

import copy
import time
from typing import Any
from urllib.parse import urlsplit

from ..core.bus import EventBus
from ..core.store import Store
from ..twin3d.furniture import furniture_glb
from ..twin3d.glb import inspect_glb
from ..twin3d.sample import apartment_layout
from .mcp_client import MCPClient, MCPError
from .mock_mcp_server import MockMCP3DServer

PROVIDER_SPECS: dict[str, dict[str, Any]] = {
    "builtin": {
        "name": "内置程序化 3D 生成器",
        "kind": "builtin",
        "description": "离线可用：按类别与尺寸程序化生成家具/家电 GLB，零成本、零依赖，适合快速搭建 L2 级数字孪生。",
        "fields": [],
    },
    "mock_mcp": {
        "name": "HomeLens Mock 3D MCP（本地演示）",
        "kind": "mcp",
        "description": "本地 MCP 服务（Streamable HTTP）：generate_object 生成单件 GLB；analyze_walkthrough 为演示用视频识别器（返回示例布局）。用于验证完整 MCP 调用链路。",
        "fields": [
            {"key": "endpoint", "label": "MCP Endpoint", "type": "url", "required": True, "placeholder": "http://127.0.0.1:8766/mcp"},
            {"key": "token", "label": "Bearer Token（可选）", "type": "password", "secret": True},
            {"key": "tool", "label": "物体生成工具名", "type": "text", "placeholder": "generate_object"},
            {"key": "vision_tool", "label": "视频理解工具名", "type": "text", "placeholder": "analyze_walkthrough"},
            {"key": "auto_start", "label": "随应用自动启动本地 Mock 服务", "type": "bool"},
        ],
    },
    "custom_mcp": {
        "name": "自定义 3D AI MCP Server",
        "kind": "mcp",
        "description": "接入任何暴露 MCP（Streamable HTTP）的 3D AI 工具：填 endpoint 与工具名即可。工具需返回含 glb_base64 或 glb_url 的 JSON 文本结果；若工具参数不同，可在 docs/mcp-3d.md 查看适配约定。",
        "fields": [
            {"key": "label", "label": "显示名称", "type": "text", "placeholder": "例如：混元 3D MCP / Tripo MCP"},
            {"key": "endpoint", "label": "MCP Endpoint", "type": "url", "required": True, "placeholder": "https://your-3d-mcp.example.com/mcp"},
            {"key": "token", "label": "Bearer Token（可选）", "type": "password", "secret": True},
            {"key": "tool", "label": "物体生成工具名", "type": "text", "placeholder": "generate_object"},
            {"key": "vision_tool", "label": "视频理解工具名（可选）", "type": "text", "placeholder": "analyze_walkthrough"},
        ],
    },
}

DEFAULT_PROVIDER_CONFIG: dict[str, dict[str, Any]] = {
    "builtin": {"enabled": True, "config": {}},
    "mock_mcp": {"enabled": True, "config": {
        "endpoint": "http://127.0.0.1:8766/mcp", "token": "", "tool": "generate_object",
        "vision_tool": "analyze_walkthrough", "auto_start": True,
    }},
    "custom_mcp": {"enabled": False, "config": {
        "label": "自定义 3D AI MCP", "endpoint": "", "token": "", "tool": "generate_object", "vision_tool": "",
    }},
}


class AI3DService:
    def __init__(self, store: Store, bus: EventBus | None = None, *, start_mock: bool = True) -> None:
        self.store = store
        self.bus = bus
        self._mock_server: MockMCP3DServer | None = None
        self._mock_error: str = ""
        self._ensure_defaults()
        if start_mock:
            self._maybe_start_mock()

    # ------------------------------------------------------------------ config
    def _ensure_defaults(self) -> None:
        cfg = self.store.load_config()
        providers = cfg.setdefault("ai_providers", {})
        changed = False
        for pid, defaults in DEFAULT_PROVIDER_CONFIG.items():
            entry = providers.get(pid)
            if not isinstance(entry, dict):
                providers[pid] = copy.deepcopy(defaults)
                changed = True
                continue
            if "enabled" not in entry:
                entry["enabled"] = defaults["enabled"]
                changed = True
            entry.setdefault("config", {})
            for k, v in defaults["config"].items():
                if k not in entry["config"]:
                    entry["config"][k] = v
                    changed = True
        if changed:
            self.store.save_config(cfg)

    def _entry(self, pid: str) -> dict[str, Any]:
        cfg = self.store.load_config()
        return cfg.setdefault("ai_providers", {}).setdefault(pid, copy.deepcopy(DEFAULT_PROVIDER_CONFIG[pid]))

    def _merged(self, pid: str, incoming: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = PROVIDER_SPECS[pid]
        merged = copy.deepcopy(base if base is not None else self._entry(pid).get("config", {}))
        incoming = incoming or {}
        for f in spec["fields"]:
            key = f["key"]
            if key not in incoming:
                continue
            val = incoming[key]
            if f.get("secret"):
                if val in (None, "", "••••••••"):
                    continue
                merged[key] = str(val)
            elif f.get("type") == "bool":
                merged[key] = bool(val)
            else:
                merged[key] = "" if val is None else str(val).strip()
        defaults = DEFAULT_PROVIDER_CONFIG[pid]["config"]
        for k, v in defaults.items():
            merged.setdefault(k, v)
        return merged

    def _public_config(self, pid: str, cfg: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        spec = PROVIDER_SPECS[pid]
        out: dict[str, Any] = {}
        secrets_set: list[str] = []
        for f in spec["fields"]:
            v = cfg.get(f["key"], "")
            if f.get("secret"):
                if v:
                    secrets_set.append(f["key"])
                out[f["key"]] = ""
            else:
                out[f["key"]] = v
        return out, secrets_set

    def _public(self, pid: str) -> dict[str, Any]:
        spec = PROVIDER_SPECS[pid]
        entry = self._entry(pid)
        pub_cfg, secrets_set = self._public_config(pid, entry.get("config") or {})
        name = spec["name"]
        if pid == "custom_mcp" and entry.get("config", {}).get("label"):
            name = entry["config"]["label"]
        status = "ready"
        status_text = "就绪"
        error = ""
        if not entry.get("enabled"):
            status, status_text = "disabled", "未启用"
        elif spec["kind"] == "mcp":
            endpoint = str(entry.get("config", {}).get("endpoint") or "").strip()
            if not endpoint.startswith(("http://", "https://")):
                status, status_text, error = "unconfigured", "待配置", "请填写 MCP Endpoint"
            elif pid == "mock_mcp" and self._mock_server is not None:
                status_text = "就绪（本地 Mock 运行中）"
            elif pid == "mock_mcp" and self._mock_error:
                status_text = "就绪（外部 Mock 服务）"
        return {
            "id": pid,
            "name": name,
            "kind": spec["kind"],
            "description": spec["description"],
            "fields": spec["fields"],
            "enabled": bool(entry.get("enabled")),
            "status": status,
            "status_text": status_text,
            "error": error,
            "config": pub_cfg,
            "secrets_set": secrets_set,
            "endpoint": str(entry.get("config", {}).get("endpoint") or ""),
        }

    def list_providers(self) -> list[dict[str, Any]]:
        return [self._public(pid) for pid in PROVIDER_SPECS]

    def get_provider(self, pid: str) -> dict[str, Any]:
        if pid not in PROVIDER_SPECS:
            raise KeyError(pid)
        return self._public(pid)

    def set_provider(self, pid: str, *, enabled: bool | None = None, config: dict[str, Any] | None = None) -> dict[str, Any]:
        if pid not in PROVIDER_SPECS:
            raise KeyError(pid)
        cfg = self.store.load_config()
        entry = cfg.setdefault("ai_providers", {}).setdefault(pid, copy.deepcopy(DEFAULT_PROVIDER_CONFIG[pid]))
        old_cfg = entry.setdefault("config", {})
        if config is not None:
            merged = self._merged(pid, config, base=old_cfg)
            endpoint = str(merged.get("endpoint") or "").strip()
            if endpoint and not endpoint.startswith(("http://", "https://")):
                raise ValueError("MCP Endpoint 需要以 http:// 或 https:// 开头")
            entry["config"] = merged
        if enabled is not None:
            entry["enabled"] = bool(enabled)
        self.store.save_config(cfg)
        if pid == "mock_mcp" and self._mock_server is None and entry.get("enabled") and entry["config"].get("auto_start"):
            self._maybe_start_mock()
        if self.bus is not None:
            self.bus.publish("providers_changed", {"provider": pid})
        return self._public(pid)

    def test_provider(self, pid: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
        if pid not in PROVIDER_SPECS:
            return {"ok": False, "message": "未知的 3D AI 服务"}
        spec = PROVIDER_SPECS[pid]
        merged = self._merged(pid, config or {})
        if spec["kind"] == "builtin":
            return {"ok": True, "message": "内置程序化 3D 生成器可用（离线）"}
        endpoint = str(merged.get("endpoint") or "").strip()
        if not endpoint.startswith(("http://", "https://")):
            return {"ok": False, "message": "请先填写合法的 MCP Endpoint（http:// 或 https://）"}
        try:
            client = MCPClient(endpoint, str(merged.get("token") or ""), timeout=10)
            details = client.test_connection()
            client.close()
            tools = details.get("tools", [])
            want = str(merged.get("tool") or "generate_object").strip() or "generate_object"
            info = details.get("server_info", {})
            server_name = info.get("name") or info.get("title") or "MCP Server"
            if want not in tools:
                return {"ok": False, "message": f"已连上 {server_name}，但工具列表中没有 {want}（现有：{', '.join(tools) or '无'}）。请在配置里改成实际工具名。",
                        "details": details}
            return {"ok": True, "message": f"已连上 {server_name}（协议 {details.get('protocol_version')}），发现 {len(tools)} 个工具：{', '.join(tools)}",
                    "details": details}
        except MCPError as exc:
            return {"ok": False, "message": f"MCP 连接失败：{exc}"}

    # ------------------------------------------------------------------ embedded mock
    def _maybe_start_mock(self) -> None:
        entry = self._entry("mock_mcp")
        if not entry.get("enabled") or not entry.get("config", {}).get("auto_start"):
            return
        endpoint = str(entry.get("config", {}).get("endpoint") or "")
        parts = urlsplit(endpoint)
        if parts.hostname not in ("127.0.0.1", "localhost") or not parts.port:
            return
        # 端口已被占用：视为已有 Mock 服务或其他服务在运行，不重复启动
        import socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.25)
        busy = sock.connect_ex((parts.hostname, parts.port)) == 0
        sock.close()
        if busy:
            self._mock_error = "端口已被占用，使用已有服务"
            return
        try:
            srv = MockMCP3DServer("127.0.0.1", parts.port)
            srv.start()
            self._mock_server = srv
            self._mock_error = ""
        except OSError as exc:
            self._mock_error = f"启动失败：{exc}"

    def stop(self) -> None:
        if self._mock_server is not None:
            try:
                self._mock_server.stop()
            except Exception:  # noqa: BLE001
                pass
            self._mock_server = None

    # ------------------------------------------------------------------ generation API
    def make_client(self, pid: str) -> MCPClient:
        entry = self._entry(pid)
        if not entry.get("enabled"):
            raise MCPError(f"3D AI 服务 {PROVIDER_SPECS[pid]['name']} 未启用")
        endpoint = str(entry.get("config", {}).get("endpoint") or "").strip()
        if not endpoint:
            raise MCPError("MCP Endpoint 未配置")
        return MCPClient(endpoint, str(entry.get("config", {}).get("token") or ""), timeout=120)

    def generate_object_bytes(self, pid: str, item: dict[str, Any], *, views: list[str] | None = None) -> tuple[bytes, dict[str, Any]]:
        if pid == "builtin":
            data = furniture_glb(item["category"], item["size"])
            return data, {"generator": "builtin", "method": "procedural"}
        entry = self._entry(pid)
        cfg = entry.get("config", {})
        tool = str(cfg.get("tool") or "generate_object").strip() or "generate_object"
        client = self.make_client(pid)
        try:
            args: dict[str, Any] = {"category": item["category"], "label": item.get("label", ""), "size": item["size"]}
            if views:
                args["views"] = views
            result = client.call_tool(tool, args)
            data = MCPClient.decode_glb_result(result)
            info = inspect_glb(data)  # 校验 GLB 合法
            return data, {"generator": result.get("generator") or cfg.get("label") or pid, "tool": tool,
                          "triangles": info["triangles"], "views_used": result.get("views_used", len(views or []))}
        finally:
            client.close()

    def analyze_walkthrough(self, pid: str, frames: list[str], *, name: str | None = None, rooms_hint: int = 5) -> dict[str, Any]:
        if pid == "builtin":
            layout = apartment_layout()
            return {
                "name": name or layout["name"], "rooms": layout["rooms"], "walls": layout["walls"],
                "objects": [{k: it[k] for k in ("room_id", "category", "label", "position", "size", "rotation_y", "confidence")} for it in layout["items"]],
                "recognition": {"provider": "builtin", "tool": "demo_layout", "mode": "demo", "frames_used": len(frames),
                                "note": "内置演示识别器返回示例三居室；请接入真实视频理解 / 3D 重建 MCP 或改用扫描 JSON。"},
            }
        cfg = self._entry(pid).get("config", {})
        tool = str(cfg.get("vision_tool") or "").strip()
        if not tool:
            raise MCPError("该 3D AI 服务未配置「视频理解工具名」，无法做视频 → 户型理解；请改用扫描 JSON，或在服务配置里填写 vision_tool")
        client = self.make_client(pid)
        try:
            result = client.call_tool(tool, {"frames": frames, "name": name or "视频识别户型", "rooms_hint": rooms_hint})
            if not isinstance(result, dict) or not isinstance(result.get("rooms"), list) or not isinstance(result.get("objects"), list):
                raise MCPError(f"MCP 工具 {tool} 返回中缺少 rooms / objects 数组")
            rec = result.get("recognition") or {"provider": cfg.get("label") or pid, "tool": tool, "mode": "mcp", "frames_used": len(frames)}
            result["recognition"] = rec
            return result
        finally:
            client.close()