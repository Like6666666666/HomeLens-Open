"""本地 Mock 3D MCP Server：实现 MCP Streamable HTTP 协议，供演示与测试完整 MCP 链路。

工具：
- generate_object(category, label, size?, color?, views?) -> glb_base64
- analyze_walkthrough(frames[], rooms_hint?, name?) -> 示例户型（演示用视频识别器）

真实使用时，把「接入中心 → 3D AI 服务」的 MCP endpoint 指向任意真实 3D AI MCP 即可；
本服务也可作为对接真实服务时的协议参考实现。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..twin3d.furniture import furniture_glb
from ..twin3d.glb import inspect_glb
from ..twin3d.sample import apartment_layout

SERVER_NAME = "homelens-mock-3d-mcp"
SERVER_VERSION = "0.3.0"
PROTOCOL_VERSION = "2025-03-26"

DEFAULT_SIZES: dict[str, list[float]] = {
    "sofa": [2.1, 0.85, 0.9], "bed": [1.8, 0.55, 2.0], "table": [1.2, 0.75, 0.7],
    "chair": [0.5, 0.85, 0.5], "tv": [1.5, 1.0, 0.35], "ac": [0.95, 0.3, 0.24],
    "fridge": [0.75, 1.85, 0.7], "lamp": [0.45, 1.55, 0.45], "wardrobe": [1.6, 2.0, 0.55],
    "sink": [0.8, 0.85, 0.5], "toilet": [0.42, 0.78, 0.68], "counter": [2.0, 0.9, 0.6],
    "desk": [1.0, 0.75, 1.5], "plant": [0.55, 0.95, 0.55], "default": [0.6, 0.6, 0.6],
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "generate_object",
        "description": "根据类别 / 标签 / 尺寸生成单件家具或家电的 GLB 模型（适配多视角参考的物体级 3D 生成；演示服务使用程序化几何体）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "物品类别，如 sofa / bed / tv / ac / fridge"},
                "label": {"type": "string", "description": "中文名称，如 沙发"},
                "size": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                         "description": "[宽, 高, 深]，单位米"},
                "color": {"type": "string", "description": "可选主色 #RRGGBB"},
                "views": {"type": "array", "items": {"type": "string"},
                          "description": "可选：多视角参考图（URL 或 data URL）。真实 3D AI MCP（Hunyuan3D / Tripo / Meshy 等）用它生成外观"},
            },
            "required": ["category"],
        },
    },
    {
        "name": "analyze_walkthrough",
        "description": "从走位视频关键帧推断户型与物品清单（演示识别器：返回示例三居室布局，响应中 recognition.mode=demo）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frames": {"type": "array", "items": {"type": "string"}, "description": "抽帧图片（文件名或 data URL）"},
                "rooms_hint": {"type": "number", "description": "期望房间数的提示"},
                "name": {"type": "string", "description": "户型名称"},
            },
            "required": ["frames"],
        },
    },
]


def _tool_result(payload: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}


def _tool_error(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


class MockMCP3DServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8766, *, force_sse: bool = False) -> None:
        self.force_sse = force_sse
        self._httpd = ThreadingHTTPServer((host, port), _make_handler(self))
        self._httpd.daemon_threads = True
        self.host, self.port = self._httpd.server_address[0], self._httpd.server_address[1]
        self._thread: threading.Thread | None = None

    @property
    def endpoint(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.1},
                                        name="mock-3d-mcp", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)


def _make_handler(srv: MockMCP3DServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
            return None

        # ---- helpers
        def _send_json(self, obj: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_empty(self, status: int = 202, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _send_sse(self, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
            body = ("event: message\ndata: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        # ---- HTTP verbs
        def do_GET(self) -> None:  # noqa: N802
            if self.path.rstrip("/") == "/health":
                self._send_json({"ok": True, "server": SERVER_NAME, "version": SERVER_VERSION,
                                 "tools": [t["name"] for t in TOOLS], "protocol": PROTOCOL_VERSION})
            else:
                self._send_json({"error": "Not Found"}, status=404)

        def do_DELETE(self) -> None:  # noqa: N802
            self._send_empty(200)

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?")[0].rstrip("/") not in ("/mcp", ""):
                self._send_json({"error": "Not Found"}, status=404)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 4 * 1024 * 1024:
                    self._send_json({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "请求体为空或过大"}}, status=400)
                    return
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send_json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status=400)
                return
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                self._send_json({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, status=400)
                return
            method = msg.get("method")
            msg_id = msg.get("id")
            is_notification = "id" not in msg

            if method == "initialize":
                sid = uuid.uuid4().hex
                result = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": "HomeLens Mock 3D MCP：generate_object / analyze_walkthrough（演示识别器）",
                }
                extra = {"Mcp-Session-Id": sid}
                if srv.force_sse:
                    self._send_sse({"jsonrpc": "2.0", "id": msg_id, "result": result}, extra)
                else:
                    self._send_json({"jsonrpc": "2.0", "id": msg_id, "result": result}, extra_headers=extra)
                return
            if is_notification:
                self._send_empty(202)
                return
            if method == "ping":
                self._send_json({"jsonrpc": "2.0", "id": msg_id, "result": {}})
                return
            if method == "tools/list":
                self._send_json({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}})
                return
            if method == "tools/call":
                params = msg.get("params") or {}
                name = params.get("name")
                args = params.get("arguments") or {}
                try:
                    if name == "generate_object":
                        result = _call_generate_object(args)
                    elif name == "analyze_walkthrough":
                        result = _call_analyze_walkthrough(args)
                    else:
                        result = _tool_error(f"未知工具：{name}")
                except Exception as exc:  # noqa: BLE001
                    result = _tool_error(f"工具 {name} 执行失败：{exc}")
                self._send_json({"jsonrpc": "2.0", "id": msg_id, "result": result})
                return
            self._send_json({"jsonrpc": "2.0", "id": msg_id,
                             "error": {"code": -32601, "message": f"Method not found: {method}"}})

    return Handler


def _call_generate_object(args: dict[str, Any]) -> dict[str, Any]:
    category = str(args.get("category") or "").strip()
    if not category:
        return _tool_error("缺少必填参数 category")
    label = str(args.get("label") or category)
    size = args.get("size")
    if not (isinstance(size, list) and len(size) == 3 and all(isinstance(x, (int, float)) and 0.05 <= x <= 20 for x in size)):
        size = DEFAULT_SIZES.get(category, DEFAULT_SIZES["default"])
    color = args.get("color") if isinstance(args.get("color"), str) else None
    views = args.get("views") if isinstance(args.get("views"), list) else []
    data = furniture_glb(category, [float(x) for x in size], color)
    info = inspect_glb(data)
    payload = {
        "format": "glb",
        "generator": SERVER_NAME,
        "category": category,
        "label": label,
        "size": [float(x) for x in size],
        "views_used": len(views),
        "triangles": info["triangles"],
        "glb_base64": base64.b64encode(data).decode("ascii"),
    }
    return _tool_result(payload)


def _call_analyze_walkthrough(args: dict[str, Any]) -> dict[str, Any]:
    frames = args.get("frames")
    if not isinstance(frames, list) or not frames:
        return _tool_error("缺少 frames（视频关键帧）")
    layout = apartment_layout()
    payload = {
        "name": str(args.get("name") or layout["name"]),
        "rooms": layout["rooms"],
        "walls": layout["walls"],
        "objects": [
            {k: it[k] for k in ("room_id", "category", "label", "position", "size", "rotation_y", "confidence")}
            for it in layout["items"]
        ],
        "recognition": {
            "provider": SERVER_NAME,
            "tool": "analyze_walkthrough",
            "mode": "demo",
            "frames_used": len(frames),
            "rooms_hint": args.get("rooms_hint"),
            "note": "Mock 识别器返回示例三居室布局；接入真实视频理解 / 3D 重建 MCP 后替换此工具即可。",
        },
    }
    return _tool_result(payload)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="HomeLens Mock 3D MCP Server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--sse", action="store_true", help="强制以 text/event-stream 响应（测试用）")
    args = ap.parse_args(argv)
    srv = MockMCP3DServer(args.host, args.port, force_sse=args.sse)
    srv.start()
    print(f"[mock-3d-mcp] {srv.endpoint}  (Ctrl+C 退出)", flush=True)
    try:
        while True:
            threading.Event().wait(3600)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())