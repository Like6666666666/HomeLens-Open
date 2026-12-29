"""MCP（Model Context Protocol）客户端：Streamable HTTP + JSON-RPC 2.0。

只依赖标准库，支持 application/json 与 text/event-stream 两种响应，
自动维护 Mcp-Session-Id 与协议版本头，用于把外部「3D AI 模型 MCP」工具接入生成管线。
"""
from __future__ import annotations

import base64
import json
import os
import time
from typing import Any

from ..adapters._http import HttpConnectionError, HttpError, request_raw

PROTOCOL_VERSION = "2025-03-26"
CLIENT_INFO = {"name": "HomeLens", "version": "0.3.0"}


class MCPError(Exception):
    pass


class MCPConnectionError(MCPError):
    pass


class MCPToolError(MCPError):
    pass


def _parse_sse(text: str, want_id: Any = None) -> dict[str, Any] | None:
    """从 SSE 响应中解析出 JSON-RPC 响应消息。"""
    candidates: list[dict[str, Any]] = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        data_lines = [ln[5:].strip() for ln in block.split("\n") if ln.startswith("data:")]
        if not data_lines:
            continue
        payload = "\n".join(data_lines)
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        candidates.append(obj)
    if not candidates:
        return None
    if want_id is not None:
        for obj in candidates:
            if isinstance(obj, dict) and obj.get("id") == want_id:
                return obj
    return candidates[-1] if isinstance(candidates[-1], dict) else None


class MCPClient:
    def __init__(self, endpoint: str, token: str = "", *, timeout: float = 60.0,
                 headers: dict[str, str] | None = None) -> None:
        self.endpoint = (endpoint or "").strip()
        if not self.endpoint.startswith(("http://", "https://")):
            raise MCPError("MCP endpoint 需要以 http:// 或 https:// 开头")
        self.token = (token or "").strip()
        self.timeout = timeout
        self.extra_headers = dict(headers or {})
        self.session_id: str | None = None
        self.server_info: dict[str, Any] = {}
        self.protocol_version: str = PROTOCOL_VERSION
        self._next_id = 0
        self._initialized = False
        self._tool_cache: list[dict[str, Any]] | None = None

    # ------------------------------------------------------------------ low level
    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self.protocol_version,
        }
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        h.update(self.extra_headers)
        return h

    def _raw_request(self, payload: dict[str, Any], *, notification: bool = False) -> tuple[int, dict[str, str], bytes]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            return request_raw("POST", self.endpoint, headers=self._headers(), data=data, timeout=self.timeout)
        except HttpConnectionError as exc:
            raise MCPConnectionError(str(exc)) from None
        except HttpError as exc:
            raise MCPError(f"MCP 服务返回 HTTP {exc.status}：{exc.body[:200]}") from None

    def _rpc(self, method: str, params: dict[str, Any] | None = None, *, notification: bool = False,
             _retry: bool = True) -> Any:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not notification:
            self._next_id += 1
            payload["id"] = self._next_id
            want_id = payload["id"]
        else:
            want_id = None
        try:
            status, headers, raw = self._raw_request(payload, notification=notification)
        except MCPError as exc:
            # 会话过期（404）时重新握手一次再试
            if _retry and self.session_id and "404" in str(exc) and method != "initialize":
                self._initialized = False
                self.session_id = None
                self.initialize()
                return self._rpc(method, params, notification=notification, _retry=False)
            raise
        sid = headers.get("mcp-session-id")
        if sid:
            self.session_id = sid
        if notification or status in (202, 204):
            return None
        if not raw:
            return None
        ctype = headers.get("content-type", "")
        text = raw.decode("utf-8", "replace")
        if "text/event-stream" in ctype:
            msg = _parse_sse(text, want_id)
            if msg is None:
                raise MCPError("MCP 服务返回了无法解析的 SSE 响应")
        else:
            try:
                msg = json.loads(text)
            except ValueError:
                raise MCPError(f"MCP 响应不是合法 JSON：{text[:120]}") from None
        if isinstance(msg, list):  # JSON-RPC batch
            msg = next((m for m in msg if isinstance(m, dict) and m.get("id") == want_id), None)
            if msg is None:
                raise MCPError("MCP 批量响应中没有匹配的 id")
        if not isinstance(msg, dict):
            raise MCPError("MCP 响应格式异常")
        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            if isinstance(err, dict):
                raise MCPError(f"MCP 错误 {err.get('code')}: {err.get('message')}")
            raise MCPError(f"MCP 错误：{err}")
        return msg.get("result")

    # ------------------------------------------------------------------ protocol
    def initialize(self) -> dict[str, Any]:
        result = self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        })
        if not isinstance(result, dict):
            raise MCPError("MCP initialize 响应为空")
        self.server_info = result.get("serverInfo") or {}
        self.protocol_version = str(result.get("protocolVersion") or PROTOCOL_VERSION)
        self._initialized = True
        try:
            self._rpc("notifications/initialized", notification=True)
        except MCPError:
            pass  # 某些服务不接受该通知，不影响后续调用
        return result

    def _ensure(self) -> None:
        if not self._initialized:
            self.initialize()

    def list_tools(self, refresh: bool = False) -> list[dict[str, Any]]:
        self._ensure()
        if self._tool_cache is not None and not refresh:
            return self._tool_cache
        result = self._rpc("tools/list", {})
        tools = result.get("tools") if isinstance(result, dict) else None
        if not isinstance(tools, list):
            raise MCPError("MCP tools/list 返回格式异常")
        self._tool_cache = tools
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self._ensure()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if not isinstance(result, dict):
            raise MCPError("MCP tools/call 返回格式异常")
        texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
        text = "\n".join(t for t in texts if t)
        if result.get("isError"):
            raise MCPToolError(text or f"MCP 工具 {name} 执行失败")
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                pass
            return {"text": text}
        return result

    def close(self) -> None:
        """尽力通知服务端结束会话（可选，不依赖其成功）。"""
        if self.session_id:
            try:
                req = __import__("urllib.request").request.Request(self.endpoint, method="DELETE", headers=self._headers())
                __import__("urllib.request").request.urlopen(req, timeout=2)
            except Exception:  # noqa: BLE001
                pass
        self.session_id = None
        self._initialized = False

    # ------------------------------------------------------------------ helpers
    def test_connection(self) -> dict[str, Any]:
        init = self.initialize()
        tools = self.list_tools(refresh=True)
        return {
            "server_info": self.server_info,
            "protocol_version": self.protocol_version,
            "tools": [t.get("name") for t in tools if isinstance(t, dict)],
        }

    @staticmethod
    def decode_glb_result(result: dict[str, Any]) -> bytes:
        """从工具返回中取出 GLB 字节：支持 glb_base64 / glb_url / url。"""
        if isinstance(result.get("glb_base64"), str) and result["glb_base64"]:
            try:
                return base64.b64decode(result["glb_base64"])
            except Exception as exc:  # noqa: BLE001
                raise MCPError(f"glb_base64 解码失败：{exc}") from None
        url = result.get("glb_url") or result.get("url")
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            try:
                _status, _headers, raw = request_raw("GET", url, timeout=60)
            except (HttpConnectionError, HttpError) as exc:
                raise MCPError(f"下载 MCP 生成的 GLB 失败：{exc}") from None
            if len(raw) > 80 * 1024 * 1024:
                raise MCPError("MCP 返回的 GLB 文件过大（>80MB）")
            return raw
        raise MCPError("MCP 工具未返回 glb_base64 或 glb_url，无法取得 3D 文件")