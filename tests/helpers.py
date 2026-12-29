"""测试辅助：本地假 HTTP 服务、等待工具、临时目录。"""
from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeHTTP:
    """极简可编程 HTTP 服务：respond(method, path, headers, body) -> (status, payload, ctype)。"""

    def __init__(self, respond):
        self.respond = respond
        self.requests = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):  # noqa: A003
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length > 0 else b""
                rec = {"method": self.command, "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}
                with outer.lock:
                    outer.requests.append(rec)
                try:
                    status, payload, ctype = outer.respond(self.command, self.path, rec["headers"], body)
                except Exception as exc:  # noqa: BLE001
                    status, payload, ctype = 500, {"error": str(exc)}, "application/json"
                if isinstance(payload, (dict, list)):
                    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    ctype = ctype or "application/json; charset=utf-8"
                elif isinstance(payload, str):
                    data = payload.encode("utf-8")
                    ctype = ctype or "text/plain; charset=utf-8"
                else:
                    data = payload or b""
                    ctype = ctype or "application/octet-stream"
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            do_GET = _handle
            do_POST = _handle
            do_PUT = _handle
            do_DELETE = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:  # noqa: BLE001
            pass

    def json_requests(self, method=None, prefix=None):
        out = []
        with self.lock:
            for r in self.requests:
                if method and r["method"] != method:
                    continue
                if prefix and not r["path"].startswith(prefix):
                    continue
                try:
                    r = dict(r)
                    r["json"] = json.loads(r["body"].decode("utf-8")) if r["body"] else None
                except Exception:  # noqa: BLE001
                    pass
                out.append(r)
        return out


def wait_until(pred, timeout=5.0, interval=0.05):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = pred()
        if last:
            return last
        time.sleep(interval)
    return last


def free_udp_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def free_tcp_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port