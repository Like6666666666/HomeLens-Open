"""HomeLens HTTP 服务：静态前端 + REST API + SSE 事件流 + 户型/GLB 媒体文件。"""
from __future__ import annotations

import json
import mimetypes
import os
import queue
import re
import socketserver
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import APP_NAME, __version__
from .adapters._http import HttpConnectionError, HttpError
from .ai.mcp_client import MCPError
from .ai.pipeline import JobManager
from .ai.providers import AI3DService
from .core import (CAPABILITY_SPECS, CATEGORY_LABELS, AdapterExecutionError, CapabilityError, DeviceNotFound,
                   EventBus, HomeCore, PlatformNotFound, Store)
from .twin3d import schema
from .twin3d.package import (bind_item, import_package_bytes, load_house_public, reset_house, unbind_item)
from .twin3d.sample import build_sample_package, example_scan_payload
from .twin3d.schema import PackageError, safe_member_path
from .powerlens.service import PowerService
from .fish import FishStateService

WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_DIR = WEB_DIR / "static"
JSON_BODY_LIMIT = 8 * 1024 * 1024
RAW_BODY_LIMIT = 310 * 1024 * 1024

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".wasm": "application/wasm",
}


class HomeLensApp:
    def __init__(self, data_dir: str | os.PathLike[str], *, start_mock: bool = True,
                 auto_start: bool = True, poll_interval: float = 2.0,
                 start_powerlens: bool = True, powerlens_lan: bool | None = None,
                 powerlens_interval: float = 1.0, powerlens_udp_port: int | None = None) -> None:
        self.store = Store(data_dir)
        self.bus = EventBus()
        self.auto_start = bool(auto_start)
        self._powerlens_port = 0
        # 内嵌 PowerLens：电脑实时功耗 / 整机性能采集 + 局域网聚合（可在 create_server 里关掉，如单元测试）
        self.power: PowerService | None = None
        if start_powerlens:
            if powerlens_lan is None:
                powerlens_lan = os.environ.get("HOMELENS_POWERLENS_LAN", "1").strip().lower() not in ("0", "false", "no", "off")
            if powerlens_udp_port is None and os.environ.get("HOMELENS_POWERLENS_UDP", "").strip().isdigit():
                powerlens_udp_port = int(os.environ["HOMELENS_POWERLENS_UDP"])
            self.power = PowerService(
                self.store.root / "powerlens",
                http_port=0,
                interval=powerlens_interval,
                lan=bool(powerlens_lan),
                udp_port=powerlens_udp_port,
            )
        self.services: dict[str, Any] = {"power": self.power} if self.power is not None else {}
        self.core = HomeCore(self.store, self.bus, auto_start=False, poll_interval=poll_interval,
                             services=self.services)
        # DeepSeek 大肥鱼状态机：扫地机 / Steam / 手机亮屏 / 夜深 / 手表睡眠信号 → 3D 角色状态
        self.fish = FishStateService(self.core, self.power, self.store)
        self.ai = AI3DService(self.store, self.bus, start_mock=start_mock)
        self.jobs = JobManager(self.store, self.ai, self.bus)
        if auto_start:
            self.core.start()

    def attach_powerlens_port(self, port: int, bind_host: str | None = None) -> None:
        """HTTP 服务完成端口绑定后调用：把真实端口告诉内嵌 PowerLens（局域网信标/本机节点要用）。"""
        self._powerlens_port = int(port)
        if self.power is not None and self.auto_start:
            self.power.start(http_port=self._powerlens_port, bind_host=bind_host)

    def enable_powerlens(self, *, http_port: int = 0, bind_host: str | None = None,
                         interval: float = 1.0, lan: bool = True,
                         udp_port: int | None = None) -> None:
        """延迟启用内嵌 PowerLens（Android 启动桥用）。

        在服务端口绑定、首屏返回之后再于后台线程调用，把 psutil / 网卡枚举 / UDP 监听等
        可能较慢或受限的初始化移出启动关键路径；重复调用幂等。
        """
        if self.power is not None:
            return
        self.power = PowerService(
            self.store.root / "powerlens",
            http_port=int(http_port or 0),
            interval=interval,
            lan=bool(lan),
            udp_port=udp_port,
        )
        self.services["power"] = self.power
        self.core.services["power"] = self.power
        try:
            self.fish.power = self.power
        except Exception:  # noqa: BLE001
            pass
        self._powerlens_port = int(http_port or 0)
        if self.auto_start:
            self.power.start(http_port=self._powerlens_port, bind_host=bind_host)

    def stop(self) -> None:
        self.core.stop()
        self.ai.stop()
        if self.power is not None:
            self.power.stop()

    # ---- helpers
    def house_payload(self) -> dict[str, Any] | None:
        return load_house_public(self.store, self.core)

    def sample_zip_path(self) -> Path:
        path = self.store.samples_dir / "sample_house_v1.zip"
        if not path.exists():
            build_sample_package(path, source="demo", provider="builtin")
        return path


class HomeLensServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self) -> None:
        # 仅 Android 启动桥（android_bridge 设置 HOMELENS_ANDROID_BRIDGE=1）跳过 Python 3.12
        # HTTPServer.server_bind 里的 socket.getfqdn(host) 反向 DNS：Android 沙箱中可能长时间阻塞。
        # 桌面端（.exe/.dmg/CLI）仍走标准库原实现。
        if os.environ.get("HOMELENS_ANDROID_BRIDGE") != "1":
            return super().server_bind()
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def __init__(self, addr: tuple[str, int], app: HomeLensApp) -> None:
        self.app = app
        super().__init__(addr, HomeLensHandler)
        try:
            self.app.attach_powerlens_port(self.server_address[1], self.server_address[0])
        except Exception:  # noqa: BLE001 - PowerLens 启动失败绝不能拖垮主服务
            traceback.print_exc()

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            self.app.stop()


class HomeLensHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: HomeLensServer  # type: ignore[assignment]

    # ------------------------------------------------------------------ logging
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if os.environ.get("HOMELENS_HTTP_LOG") == "1":
            sys.stderr.write("[http] " + (fmt % args) + "\n")

    @property
    def app(self) -> HomeLensApp:
        return self.server.app

    # ------------------------------------------------------------------ io helpers
    def _send_bytes(self, data: bytes, status: int = 200, ctype: str = "application/octet-stream",
                    headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def _json(self, obj: Any, status: int = 200, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, status=status, ctype="application/json; charset=utf-8", headers=headers)

    def _error(self, status: int, message: str, **extra: Any) -> None:
        payload = {"ok": False, "error": message}
        payload.update(extra)
        self._json(payload, status=status)

    def _read_body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("Content-Length 非法") from None
        if length < 0:
            raise ValueError("Content-Length 非法")
        if length > limit:
            raise ValueError(f"请求体过大（上限 {limit // (1024 * 1024)} MB）")
        if length == 0:
            return b""
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("请求体不完整")
        return data

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body(JSON_BODY_LIMIT)
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValueError("请求体不是合法的 JSON") from None
        if not isinstance(obj, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    def _serve_file(self, base: Path, rel: str, *, cache: bool = False, download_name: str | None = None) -> None:
        rel = unquote(rel)
        if rel.startswith("/"):
            rel = rel[1:]
        safe = safe_member_path(rel)
        if safe is None:
            return self._error(400, "非法文件路径")
        target = (base / safe).resolve()
        try:
            target.relative_to(base.resolve())
        except ValueError:
            return self._error(400, "非法文件路径")
        if not target.is_file():
            return self._error(404, "文件不存在")
        ctype = _MIME.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        data = target.read_bytes()
        headers = {"Cache-Control": "public, max-age=3600" if cache else "no-store"}
        if download_name:
            headers["Content-Disposition"] = f'attachment; filename="{download_name}"'
        self._send_bytes(data, ctype=ctype, headers=headers)

    # ------------------------------------------------------------------ dispatch
    def do_GET(self) -> None:  # noqa: N802
        try:
            self._dispatch_get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (PlatformNotFound, DeviceNotFound) as exc:
            self._error(404, f"对象不存在：{exc.args[0] if exc.args else exc}")
        except KeyError as exc:
            self._error(404, f"对象不存在：{exc.args[0] if exc.args else exc}")
        except PackageError as exc:
            self._error(400, str(exc), details=exc.errors)
        except (CapabilityError, ValueError) as exc:
            self._error(400, str(exc))
        except (AdapterExecutionError, MCPError, HttpError, HttpConnectionError) as exc:
            self._error(502, str(exc))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._error(500, "服务器内部错误")
            except Exception:  # noqa: BLE001
                pass

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._dispatch_post()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (PlatformNotFound, DeviceNotFound) as exc:
            self._error(404, f"对象不存在：{exc.args[0] if exc.args else exc}")
        except KeyError as exc:
            self._error(404, f"对象不存在：{exc.args[0] if exc.args else exc}")
        except PackageError as exc:
            self._error(400, str(exc), details=exc.errors)
        except CapabilityError as exc:
            self._error(400, str(exc))
        except ValueError as exc:
            self._error(400, str(exc))
        except AdapterExecutionError as exc:
            self._error(502, str(exc))
        except (MCPError, HttpError, HttpConnectionError) as exc:
            self._error(502, str(exc))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._error(500, f"服务器内部错误：{exc}")
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ GET
    def _dispatch_get(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        app = self.app

        if path in ("/", "/index.html"):
            return self._serve_file(WEB_DIR, "index.html")
        if path.startswith("/static/"):
            return self._serve_file(STATIC_DIR, path[len("/static/"):])
        if path == "/favicon.ico":
            return self._send_bytes(b"", status=204)
        if path.startswith("/media/"):
            rest = path[len("/media/"):]
            if "/" not in rest:
                return self._error(404, "文件不存在")
            house_id, rel = rest.split("/", 1)
            if not re.fullmatch(r"house-[A-Za-z0-9\-]+", house_id) or rel == "house.json" or rel.endswith("/house.json"):
                return self._error(404, "文件不存在")
            return self._serve_file(app.store.house_dir(house_id), rel, cache=True)

        if path == "/api/health":
            dev = app.core.list_devices()["summary"]
            return self._json({
                "ok": True, "app": APP_NAME, "version": __version__,
                "platforms_enabled": dev["platforms_enabled"], "devices": dev["total"],
                "house_id": (app.store.current_house_id()), "mock_3d_running": app.ai._mock_server is not None,
                "powerlens_available": bool(app.power is not None and app.power.available),
                "powerlens_embedded": app.power is not None,
            })
        if path == "/api/meta":
            return self._json({"capabilities": CAPABILITY_SPECS, "categories": CATEGORY_LABELS,
                               "version": __version__, "app": APP_NAME})
        if path == "/api/platforms":
            return self._json({"platforms": app.core.list_platforms()})
        m = re.fullmatch(r"/api/platforms/([a-z0-9_]+)", path)
        if m:
            return self._json(app.core.get_platform(m.group(1)))
        m = re.fullmatch(r"/api/platforms/([a-z0-9_]+)/authorize_url", path)
        if m:
            pid = m.group(1)
            host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
            redirect = f"http://{host}/api/oauth/{pid}/callback"
            url = app.core.begin_oauth(pid, redirect)
            return self._json({"ok": True, "url": url, "redirect_uri": redirect})
        m = re.fullmatch(r"/api/oauth/([a-z0-9_]+)/callback", path)
        if m:
            return self._oauth_callback(m.group(1), query)

        if path == "/api/devices":
            return self._json(app.core.list_devices())
        if path == "/api/fish/state":
            return self._json(app.fish.state())
        if path == "/api/house":
            return self._json({"house": app.house_payload()})
        if path == "/api/house/sample.zip":
            return self._serve_file(app.store.samples_dir, app.sample_zip_path().name, download_name="house_v1_sample.zip")
        if path == "/api/house/scan-example.json":
            data = json.dumps(example_scan_payload(), ensure_ascii=False, indent=2).encode("utf-8")
            return self._send_bytes(data, ctype="application/json; charset=utf-8",
                                    headers={"Content-Disposition": 'attachment; filename="scan-example.json"'})

        if path == "/api/ai/providers":
            return self._json({"providers": app.ai.list_providers()})
        if path == "/api/ai/jobs":
            return self._json({"jobs": app.jobs.list_jobs()})
        m = re.fullmatch(r"/api/ai/jobs/([A-Za-z0-9\-]+)", path)
        if m:
            job = app.jobs.public_job(app.jobs.get_job(m.group(1)))
            if job is None:
                return self._error(404, "任务不存在")
            return self._json(job)
        m = re.fullmatch(r"/api/ai/jobs/([A-Za-z0-9\-]+)/preview", path)
        if m:
            p = app.jobs.get_preview_path(m.group(1))
            if not p:
                return self._error(404, "预览图尚未生成")
            return self._send_bytes(p.read_bytes(), ctype="image/png", headers={"Cache-Control": "no-store"})
        m = re.fullmatch(r"/api/ai/jobs/([A-Za-z0-9\-]+)/package", path)
        if m:
            p = app.jobs.get_zip_path(m.group(1))
            if not p:
                return self._error(404, "资产包尚未生成")
            return self._send_bytes(p.read_bytes(), ctype="application/zip",
                                    headers={"Content-Disposition": 'attachment; filename="house_v1.zip"'})

        # ---- 内嵌 PowerLens（电脑功耗与性能）
        if path in ("/api/powerlens/snapshot", "/api/snapshot"):
            return self._power_snapshot()
        if path == "/api/powerlens/history":
            power = self._power_ok()
            if power is None:
                return
            limit = _int_or_zero((query.get("limit") or [None])[0])
            return self._json(power.history(limit))
        if path in ("/api/powerlens/info", "/api/info"):
            if app.power is None:
                return self._json({"available": False, "embedded": True, "home_app": "HomeLens",
                                   "app": "PowerLens", "error": "内置 PowerLens 未启用", "lan_enabled": False})
            return self._json(app.power.info())
        if path == "/api/powerlens/cluster":
            if app.power is None:
                return self._json({"enabled": False, "summary": {}, "devices": [], "history": [], "peers": [], "sync": {"available": False}})
            return self._json(app.power.cluster())
        if path == "/api/powerlens/sync":
            power = self._power_ok()
            if power is None:
                return
            return self._json(power.sync_state())
        if path == "/api/powerlens/stream":
            return self._power_stream()

        if path == "/api/events":
            return self._sse()
        return self._error(404, "接口不存在")

    # ------------------------------------------------------------------ PowerLens helpers
    def _power_ok(self):
        power = self.app.power
        if power is None:
            self._error(503, "内置 PowerLens 未启用")
            return None
        if not power.available:
            self._error(503, power.error or "内置 PowerLens 不可用")
            return None
        return power

    def _power_snapshot(self) -> None:
        power = self._power_ok()
        if power is None:
            return
        snap = power.snapshot(timeout=3.0)
        if isinstance(snap, dict) and snap.get("error") == "unavailable":
            return self._error(503, snap.get("hint") or "PowerLens 采集尚未就绪")
        return self._json(snap)

    def _power_stream(self) -> None:
        power = self._power_ok()
        if power is None:
            return
        if not power.wait_ready(3.0) or power.collector is None:
            return self._error(503, power.error or "PowerLens 采集尚未就绪")
        q = power.collector.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(b"retry: 2000\n\n")
            latest = power.collector.latest
            if latest:
                self.wfile.write(f"data: {json.dumps(latest, ensure_ascii=False, default=str)}\n\n".encode("utf-8"))
                self.wfile.flush()
            last_sent = time.time()
            while True:
                sent = False
                while q:
                    try:
                        payload = q.popleft()
                    except IndexError:
                        break
                    self.wfile.write(f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    last_sent = time.time()
                    sent = True
                if not sent:
                    if time.time() - last_sent > 12:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_sent = time.time()
                    time.sleep(0.12)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                power.collector.unsubscribe(q)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ OAuth callback (HTML)
    def _oauth_callback(self, pid: str, query: dict[str, list[str]]) -> None:
        host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
        try:
            self.app.core.complete_oauth(pid, query, fallback_redirect=f"http://{host}/api/oauth/{pid}/callback")
            html = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>授权成功</title>
<body style="font-family:system-ui;background:#0b1220;color:#e6edf6;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center"><div style="font-size:44px">✅</div><h2>授权成功</h2><p style="color:#8fa6c0">可以关闭此页面，返回 HomeLens 查看设备。</p></div></body></html>"""
            self._send_bytes(html.encode("utf-8"), ctype="text/html; charset=utf-8")
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).replace("<", "&lt;")
            html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>授权失败</title>
<body style="font-family:system-ui;background:#0b1220;color:#e6edf6;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center;max-width:560px"><div style="font-size:44px">⚠️</div><h2>授权失败</h2><p style="color:#f0a0a0">{msg}</p></div></body></html>"""
            self._send_bytes(html.encode("utf-8"), status=400, ctype="text/html; charset=utf-8")

    # ------------------------------------------------------------------ SSE
    def _sse(self) -> None:
        q = self.app.bus.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            hello = {"type": "hello", "ts": time.time(), "data": {"version": __version__}}
            self.wfile.write(f"retry: 3000\nevent: hello\ndata: {json.dumps(hello, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
            last_ping = time.time()
            while True:
                try:
                    ev = q.get(timeout=10.0)
                except queue.Empty:
                    if time.time() - last_ping > 10:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_ping = time.time()
                    continue
                payload = json.dumps({"type": ev["type"], "data": ev.get("data"), "ts": ev.get("ts")}, ensure_ascii=False)
                self.wfile.write(f"event: message\ndata: {payload}\n\n".encode("utf-8"))
                self.wfile.flush()
                last_ping = time.time()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.app.bus.unsubscribe(q)

    # ------------------------------------------------------------------ POST
    def _dispatch_post(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        app = self.app

        # ---- 平台
        m = re.fullmatch(r"/api/platforms/([a-z0-9_]+)", path)
        if m:
            pid = m.group(1)
            body = self._read_json()
            enabled = body.get("enabled")
            config = body.get("config")
            if enabled is not None and not isinstance(enabled, bool):
                raise ValueError("enabled 必须是布尔值")
            if config is not None and not isinstance(config, dict):
                raise ValueError("config 必须是对象")
            platform = app.core.set_platform(pid, enabled=enabled, config=config)
            return self._json({"ok": True, "platform": platform})
        m = re.fullmatch(r"/api/platforms/([a-z0-9_]+)/test", path)
        if m:
            body = self._read_json()
            config = body.get("config") if isinstance(body.get("config"), dict) else None
            return self._json(app.core.test_platform(m.group(1), config))

        # ---- DeepSeek 大肥鱼：场景切换 / 睡眠信号（鸿蒙手表接入点）
        if path == "/api/fish/scenario":
            body = self._read_json()
            try:
                state = app.fish.set_scenario(body.get("scenario"))
            except ValueError as exc:
                return self._error(400, str(exc))
            return self._json({"ok": True, **state})
        if path == "/api/fish/signal":
            body = self._read_json()
            state = app.fish.set_watch_signal(body)
            return self._json({"ok": True, **state})

        # ---- 设备控制
        m = re.fullmatch(r"/api/devices/(.+)/control", path)
        if m:
            device_id = unquote(m.group(1))
            body = self._read_json()
            if "capability" not in body or "value" not in body:
                raise ValueError("请求体需要 capability 和 value")
            device = app.core.execute(device_id, str(body["capability"]), body["value"])
            return self._json({"ok": True, "device": device})

        # ---- 户型
        if path == "/api/house/import":
            ctype = (self.headers.get("Content-Type") or "").lower()
            if ctype.startswith("application/json"):
                body = self._read_json()
                job_id = str(body.get("job_id") or "")
                zip_path = app.jobs.get_zip_path(job_id) if job_id else None
                if zip_path is None:
                    return self._error(404, "任务不存在或尚未生成资产包")
                data = zip_path.read_bytes()
            else:
                data = self._read_body(RAW_BODY_LIMIT)
            house = import_package_bytes(app.store, data, bus=app.bus)
            return self._json({"ok": True, "house": app.house_payload(), "id": house["id"]})
        if path == "/api/house/reset":
            reset_house(app.store, bus=app.bus)
            return self._json({"ok": True})
        m = re.fullmatch(r"/api/house/items/([^/]+)/(bind|unbind)", path)
        if m:
            item_id = unquote(m.group(1))
            action = m.group(2)
            if action == "bind":
                body = self._read_json()
                device_id = str(body.get("device_id") or "")
                if not device_id:
                    raise ValueError("缺少 device_id")
                bind_item(app.store, app.core, item_id, device_id, bus=app.bus)
            else:
                unbind_item(app.store, item_id, bus=app.bus)
            return self._json({"ok": True, "house": app.house_payload()})

        # ---- 3D AI 服务
        m = re.fullmatch(r"/api/ai/providers/([a-z0-9_]+)", path)
        if m:
            body = self._read_json()
            enabled = body.get("enabled")
            config = body.get("config")
            if enabled is not None and not isinstance(enabled, bool):
                raise ValueError("enabled 必须是布尔值")
            provider = app.ai.set_provider(m.group(1), enabled=enabled, config=config if isinstance(config, dict) else None)
            return self._json({"ok": True, "provider": provider})
        m = re.fullmatch(r"/api/ai/providers/([a-z0-9_]+)/test", path)
        if m:
            body = self._read_json()
            config = body.get("config") if isinstance(body.get("config"), dict) else None
            return self._json(app.ai.test_provider(m.group(1), config))

        # ---- 3D 生成任务
        if path == "/api/ai/jobs/upload":
            kind = (query.get("kind") or ["video"])[0]
            provider = (query.get("provider") or ["builtin"])[0]
            filename = (query.get("filename") or ["walkthrough.mp4"])[0]
            name = (query.get("name") or [None])[0]
            if kind != "video":
                raise ValueError("upload 接口仅支持 kind=video；scan 请用 JSON 提交")
            data = self._read_body(RAW_BODY_LIMIT)
            job = app.jobs.create_video_job(data, filename, provider, name=name)
            return self._json({"ok": True, "job": job}, status=202)
        if path == "/api/ai/jobs":
            body = self._read_json()
            kind = str(body.get("kind") or "demo")
            provider = str(body.get("provider") or "builtin")
            if kind == "demo":
                job = app.jobs.create_demo_job(provider)
            elif kind == "scan":
                job = app.jobs.create_scan_job(body.get("payload"), provider)
            else:
                raise ValueError("JSON 创建任务仅支持 kind=demo 或 kind=scan；视频请用 /api/ai/jobs/upload")
            return self._json({"ok": True, "job": job}, status=202)
        m = re.fullmatch(r"/api/ai/jobs/([A-Za-z0-9\-]+)/import", path)
        if m:
            zip_path = app.jobs.get_zip_path(m.group(1))
            if zip_path is None:
                return self._error(404, "任务不存在或尚未生成资产包")
            house = import_package_bytes(app.store, zip_path.read_bytes(), bus=app.bus)
            return self._json({"ok": True, "house": app.house_payload(), "id": house["id"]})

        # ---- 内嵌 PowerLens
        if path == "/api/powerlens/interval":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            try:
                value = power.set_interval(body.get("interval"))
            except ValueError as exc:
                return self._error(400, str(exc))
            return self._json({"ok": True, "interval": value})
        if path == "/api/powerlens/peers":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.add_peer(address=body.get("address"), host=body.get("host"), port=body.get("port"))
            return self._json({**result, "ok": bool(result.get("ok")), "error": result.get("error")} if not result.get("ok") else result,
                              status=200 if result.get("ok") else 400)
        if path == "/api/powerlens/scan":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.scan(str(body.get("cidr") or ""), body.get("port"))
            return self._json(result, status=200 if result.get("ok") else 400)
        # ---- 局域网功耗上传同步（push）
        if path == "/api/powerlens/sync/upload":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.sync_ingest(body, self.client_address[0] if self.client_address else None)
            return self._json(result, status=200 if result.get("ok") else 400)
        if path == "/api/powerlens/sync/targets":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.sync_add_target(body)
            return self._json(result, status=200 if result.get("ok") else 400)
        if path == "/api/powerlens/sync/config":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.sync_set_config(body)
            return self._json(result, status=200 if result.get("ok") else 400)
        if path == "/api/powerlens/sync/push":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.sync_push(body)
            # 只要请求被正确处理就返回 200；ok=False 表示有目标上传失败
            return self._json(result)
        if path == "/api/powerlens/sync/discover":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.sync_discover(body)
            return self._json(result, status=200 if result.get("ok") else 400)

        return self._error(404, "接口不存在")

    # ------------------------------------------------------------------ DELETE
    def do_DELETE(self) -> None:  # noqa: N802
        try:
            self._dispatch_delete()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._error(500, "服务器内部错误")
            except Exception:  # noqa: BLE001
                pass

    def _dispatch_delete(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/powerlens/sync/targets":
            power = self._power_ok()
            if power is None:
                return
            body = self._read_json()
            result = power.sync_remove_target(body)
            return self._json(result, status=200 if result.get("ok") else 404)
        if path != "/api/powerlens/peers":
            return self._error(404, "接口不存在")
        power = self._power_ok()
        if power is None:
            return
        body = self._read_json()
        removed = power.remove_peer(key=body.get("key"), host=body.get("host"), port=body.get("port"))
        if removed:
            return self._json({"ok": True})
        return self._error(404, "未找到该手动设备")


def _int_or_zero(raw: Any) -> int:
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def create_server(host: str = "127.0.0.1", port: int = 8765, data_dir: str | os.PathLike[str] | None = None,
                  *, start_mock: bool = True, auto_start: bool = True, poll_interval: float = 2.0,
                  start_powerlens: bool = True, powerlens_lan: bool | None = None,
                  powerlens_interval: float = 1.0, powerlens_udp_port: int | None = None) -> HomeLensServer:
    if data_dir is None:
        data_dir = os.environ.get("HOMELENS_DATA") or os.path.join(os.getcwd(), "data")
    app = HomeLensApp(data_dir, start_mock=start_mock, auto_start=auto_start, poll_interval=poll_interval,
                      start_powerlens=start_powerlens, powerlens_lan=powerlens_lan,
                      powerlens_interval=powerlens_interval, powerlens_udp_port=powerlens_udp_port)
    return HomeLensServer((host, port), app)


def serve_forever(host: str = "127.0.0.1", port: int = 8765, data_dir: str | os.PathLike[str] | None = None,
                  *, start_mock: bool = True, start_powerlens: bool = True, powerlens_lan: bool | None = None) -> None:
    srv = create_server(host, port, data_dir, start_mock=start_mock,
                        start_powerlens=start_powerlens, powerlens_lan=powerlens_lan)
    actual_port = srv.server_address[1]
    print(f"HomeLens 已启动： http://{host}:{actual_port}", flush=True)
    if srv.app.ai._mock_server is not None:
        print(f"Mock 3D MCP： {srv.app.ai._mock_server.endpoint}", flush=True)
    if srv.app.power is not None:
        if srv.app.power.available:
            lan_note = f"，局域网发现 UDP {srv.app.power.lan.udp_port}" if (srv.app.power.lan and srv.app.power.lan.enabled) else "，局域网发现已关闭"
            print(f"内嵌 PowerLens： 已启用（节点 {srv.app.power.node_id}{lan_note}）", flush=True)
        else:
            print(f"内嵌 PowerLens： 不可用（{srv.app.power.error}）", flush=True)
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()