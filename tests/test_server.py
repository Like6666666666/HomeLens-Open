"""HTTP 服务端到端测试：静态资源、平台/设备 API、户型导入与绑定、AI 3D 任务、SSE、错误码。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from urllib.parse import quote
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import free_tcp_port, wait_until  # noqa: E402
from homelens.ai.mock_mcp_server import MockMCP3DServer  # noqa: E402
from homelens.server import create_server  # noqa: E402
from homelens.twin3d.package import validate_zip_bytes  # noqa: E402
from homelens.twin3d.sample import example_scan_payload  # noqa: E402

BASE = ""


def req(method, path, *, json_body=None, raw=None, headers=None, timeout=40):
    hdrs = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def jreq(method, path, **kw):
    status, headers, body = req(method, path, **kw)
    try:
        obj = json.loads(body.decode("utf-8")) if body else {}
    except ValueError:
        obj = {"_raw": body[:200]}
    return status, obj


class ServerAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global BASE
        cls.tmp = tempfile.TemporaryDirectory(prefix="homelens-server-")
        cls.port = free_tcp_port()
        cls.mock = MockMCP3DServer("127.0.0.1", free_tcp_port())
        cls.mock.start()
        cls.srv = create_server("127.0.0.1", cls.port, cls.tmp.name, start_mock=False, auto_start=True, poll_interval=0.15)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()
        BASE = f"http://127.0.0.1:{cls.port}"
        ok = wait_until(lambda: jreq("GET", "/api/devices")[1].get("summary", {}).get("total") == 12, timeout=6)
        assert ok, "demo 平台未在超时内就绪"
        # 让 mock_mcp 指向测试用随机端口的 Mock 服务
        st, obj = jreq("POST", "/api/ai/providers/mock_mcp", json_body={"config": {"endpoint": cls.mock.endpoint, "auto_start": False}})
        assert st == 200, obj

    @classmethod
    def tearDownClass(cls):
        try:
            cls.srv.shutdown()
        finally:
            cls.srv.server_close()
        cls.mock.stop()
        cls.thread.join(timeout=3)
        cls.tmp.cleanup()

    # ------------------------------------------------------------------ 基础
    def test_static_assets_and_404(self):
        st, hdrs, body = req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", hdrs.get("Content-Type", ""))
        text = body.decode("utf-8")
        self.assertIn("HomeLens", text)
        self.assertIn("/static/app.js", text)
        self.assertIn('importmap', text)
        for path, needle in [("/static/app.js", "OrbitControls"), ("/static/style.css", ".pcard"), ("/static/vendor/three/three.module.js", "REVISION"),
                             ("/static/vendor/three/loaders/GLTFLoader.js", "GLTFLoader"), ("/static/vendor/three/controls/OrbitControls.js", "OrbitControls")]:
            st, _, body = req("GET", path)
            self.assertEqual(st, 200, path)
            self.assertIn(needle, body.decode("utf-8", "ignore"), path)
        st, _, _ = req("GET", "/favicon.ico")
        self.assertEqual(st, 204)
        st, obj = jreq("GET", "/api/does-not-exist")
        self.assertEqual(st, 404)
        self.assertFalse(obj["ok"])
        # 路径穿越尝试读 config.json：被拒绝（400/404 均可，绝不返回 200）
        st, _, _ = req("GET", "/static/../server.py")
        self.assertIn(st, (400, 404))

    def test_meta_health_platforms(self):
        st, meta = jreq("GET", "/api/meta")
        self.assertEqual(st, 200)
        self.assertEqual(meta["app"], "HomeLens")
        self.assertTrue(meta["capabilities"]["on_off"]["control"])
        self.assertEqual(meta["capabilities"]["power_w"]["unit"], "W")
        self.assertEqual(meta["categories"]["light"], "灯光")
        st, health = jreq("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["devices"], 12)
        self.assertEqual(health["platforms_enabled"], ["demo"])
        self.assertFalse(health["mock_3d_running"])
        st, plats = jreq("GET", "/api/platforms")
        self.assertEqual(st, 200)
        by = {p["id"]: p for p in plats["platforms"]}
        self.assertEqual(set(by), {"demo", "ha", "haier", "powerlens"})
        self.assertEqual(by["demo"]["status"], "connected")
        self.assertEqual(by["demo"]["device_count"], 12)
        self.assertTrue(by["demo"]["enabled"])
        self.assertEqual(by["ha"]["status"], "disabled")
        self.assertNotIn("token", by["ha"]["config"].get("__dummy__", []))
        self.assertIn("token", [f["key"] for f in by["ha"]["meta"]["config_fields"]])
        self.assertTrue(any(f.get("secret") for f in by["ha"]["meta"]["config_fields"]))
        self.assertTrue(by["haier"]["meta"]["supports_oauth"])
        self.assertEqual(by["powerlens"]["meta"]["transport"], "local")
        self.assertIn("transport_label", by["powerlens"]["meta"])
        st, one = jreq("GET", "/api/platforms/demo")
        self.assertEqual(st, 200)
        self.assertEqual(one["id"], "demo")
        st, obj = jreq("GET", "/api/platforms/nope")
        self.assertEqual(st, 404)
        self.assertFalse(obj["ok"])

    def test_platform_post_validation_and_test(self):
        st, r = jreq("POST", "/api/platforms/demo/test", json_body={})
        self.assertEqual(st, 200)
        self.assertTrue(r["ok"])
        self.assertIn("12", r["message"])
        st, r = jreq("POST", "/api/platforms/haier/test", json_body={})
        self.assertEqual(st, 200)
        self.assertFalse(r["ok"])
        self.assertIn("client_id", r["message"])
        st, obj = jreq("POST", "/api/platforms/demo", json_body={"enabled": "yes"})
        self.assertEqual(st, 400)
        st, obj = jreq("POST", "/api/platforms/demo", json_body={"enabled": True, "config": "bad"})
        self.assertEqual(st, 400)
        st, obj = jreq("POST", "/api/platforms/nope", json_body={"enabled": True})
        self.assertEqual(st, 404)
        st, obj = jreq("POST", "/api/platforms/nope/test", json_body={})
        self.assertEqual(st, 404)
        st, obj = jreq("POST", "/api/platforms/demo", raw=b"{bad json", headers={"Content-Type": "application/json"})
        self.assertEqual(st, 400)
        # 不支持 OAuth 的平台
        st, obj = jreq("GET", "/api/platforms/ha/authorize_url")
        self.assertEqual(st, 400)
        self.assertIn("OAuth", obj["error"])
        # 海尔未配置 → 400 且给出明确原因
        st, obj = jreq("GET", "/api/platforms/haier/authorize_url")
        self.assertEqual(st, 400)
        self.assertIn("client_id", obj["error"])

    def test_zero_platform_mode_via_api(self):
        st, obj = jreq("POST", "/api/platforms/demo", json_body={"enabled": False})
        self.assertEqual(st, 200)
        self.assertEqual(obj["platform"]["status"], "disabled")
        try:
            st, d = jreq("GET", "/api/devices")
            self.assertEqual(d["summary"]["total"], 0)
            self.assertEqual(d["summary"]["power_w_total"], 0.0)
            self.assertEqual(d["summary"]["platforms_enabled"], [])
            st, h = jreq("GET", "/api/house")
            if h["house"]:
                self.assertTrue(all(it["device"] is None for it in h["house"]["items"]))
                self.assertTrue(all(room["device_ids"] == [] for room in h["house"]["rooms"]))
        finally:
            st, obj = jreq("POST", "/api/platforms/demo", json_body={"enabled": True})
        ok = wait_until(lambda: jreq("GET", "/api/devices")[1]["summary"]["total"] == 12, timeout=6)
        self.assertTrue(ok)

    # ------------------------------------------------------------------ 设备
    def test_devices_list_and_control(self):
        st, d = jreq("GET", "/api/devices")
        self.assertEqual(st, 200)
        self.assertEqual(d["summary"]["total"], 12)
        self.assertEqual(d["summary"]["power_w_total"], 2021.0)
        self.assertIsInstance(d["duplicates"], list)
        light = next(x for x in d["devices"] if x["id"] == "demo:living_light")
        self.assertEqual(light["category_label"], "灯光")
        st, r = jreq("POST", "/api/devices/demo:living_light/control", json_body={"capability": "on_off", "value": False})
        self.assertEqual(st, 200, r)
        self.assertFalse(r["device"]["state"]["on_off"])
        self.assertEqual(r["device"]["state"]["power_w"], 0.0)
        st, d = jreq("GET", "/api/devices")
        self.assertEqual(d["summary"]["power_w_total"], 1997.0)
        # 重新打开
        st, r = jreq("POST", "/api/devices/demo%3Aliving_light/control", json_body={"capability": "on_off", "value": True})
        self.assertEqual(st, 200, r)
        self.assertTrue(r["device"]["state"]["on_off"])
        # 枚举 / 数值
        st, r = jreq("POST", "/api/devices/demo:living_ac/control", json_body={"capability": "hvac_mode", "value": "heat"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["device"]["state"]["hvac_mode"], "heat")
        st, r = jreq("POST", "/api/devices/demo:living_ac/control", json_body={"capability": "target_temp", "value": 22.5})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["device"]["state"]["target_temp"], 22.5)
        # 错误场景
        st, obj = jreq("POST", "/api/devices/demo:living_light/control", json_body={"capability": "brightness", "value": 999})
        self.assertEqual(st, 400)
        self.assertIn("不能大于", obj["error"])
        st, obj = jreq("POST", "/api/devices/demo:living_light/control", json_body={"capability": "power_w", "value": 1})
        self.assertEqual(st, 400)
        self.assertIn("只读", obj["error"])
        st, obj = jreq("POST", "/api/devices/demo:living_light/control", json_body={"capability": "on_off"})
        self.assertEqual(st, 400)
        st, obj = jreq("POST", "/api/devices/demo:ghost/control", json_body={"capability": "on_off", "value": True})
        self.assertEqual(st, 404)
        st, obj = jreq("POST", "/api/devices/demo:living_light/control", json_body={"capability": "nonexistent", "value": 1})
        self.assertEqual(st, 400)

    # ------------------------------------------------------------------ 户型
    def test_house_import_bind_media_and_errors(self):
        # 重置并检查空态
        st, obj = jreq("POST", "/api/house/reset", json_body={})
        self.assertEqual(st, 200)
        st, h = jreq("GET", "/api/house")
        self.assertIsNone(h["house"])
        # 示例包下载 + 示例扫描 JSON
        st, hdrs, sample = req("GET", "/api/house/sample.zip")
        self.assertEqual(st, 200)
        self.assertIn("attachment", hdrs.get("Content-Disposition", ""))
        parsed = validate_zip_bytes(sample)
        self.assertEqual(len(parsed["items"]), 23)
        st, _, scan_raw = req("GET", "/api/house/scan-example.json")
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(scan_raw)["rooms"]), 5)
        # 坏包 → 400 且带 details
        st, obj = jreq("POST", "/api/house/import", raw=b"definitely not a zip", headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 400)
        self.assertFalse(obj["ok"])
        self.assertTrue(obj.get("details"))
        # 正常导入
        st, obj = jreq("POST", "/api/house/import", raw=sample, headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["ok"])
        house_id = obj["id"]
        self.assertTrue(house_id.startswith("house-"))
        self.assertEqual(obj["house"]["stats"]["rooms"], 5)
        self.assertEqual(obj["house"]["stats"]["items"], 23)
        self.assertEqual(obj["house"]["stats"]["area_m2"], 63.0)
        self.assertTrue(obj["house"]["has_preview"])
        st, h = jreq("GET", "/api/house")
        house = h["house"]
        self.assertEqual(house["id"], house_id)
        sofa = next(it for it in house["items"] if it["id"] == "living_sofa")
        self.assertIsNone(sofa["device"])
        living = next(r for r in house["rooms"] if r["id"] == "living_room")
        self.assertIn("demo:living_light", living["device_ids"])
        self.assertEqual(living["item_count"], 6)
        # 媒体文件：GLB / 预览可访问，house.json 被禁止
        st, hdrs, glb = req("GET", f"/media/{house_id}/scene/house.glb")
        self.assertEqual(st, 200, "scene glb")
        self.assertTrue(glb.startswith(b"glTF"))
        st, hdrs, png = req("GET", f"/media/{house_id}/preview.png")
        self.assertEqual(st, 200)
        self.assertTrue(png.startswith(b"\x89PNG"))
        st, _, _ = req("GET", f"/media/{house_id}/objects/living_sofa.glb")
        self.assertEqual(st, 200)
        st, _ = jreq("GET", f"/media/{house_id}/house.json")
        self.assertEqual(st, 404)
        st, _ = jreq("GET", f"/media/house-bad!/scene/house.glb")
        self.assertEqual(st, 404)
        st, _, _ = req("GET", "/media/house-00000000-000000-ab/scene/house.glb")
        # 绑定 / 解绑
        st, r = jreq("POST", "/api/house/items/living_sofa/bind", json_body={"device_id": "demo:living_light"})
        self.assertEqual(st, 200, r)
        sofa = next(it for it in r["house"]["items"] if it["id"] == "living_sofa")
        self.assertEqual(sofa["device"]["name"], "客厅主灯")
        self.assertEqual(r["house"]["bindings"], {"living_sofa": "demo:living_light"})
        st, r = jreq("POST", "/api/house/items/living_sofa/bind", json_body={})
        self.assertEqual(st, 400)
        st, r = jreq("POST", "/api/house/items/living_sofa/bind", json_body={"device_id": "demo:ghost"})
        self.assertEqual(st, 404)
        st, r = jreq("POST", "/api/house/items/ghost/bind", json_body={"device_id": "demo:living_light"})
        self.assertEqual(st, 404)
        st, r = jreq("POST", "/api/house/items/living_sofa/unbind", json_body={})
        self.assertEqual(st, 200)
        self.assertEqual(r["house"]["bindings"], {})
        self.assertIsNone(next(it for it in r["house"]["items"] if it["id"] == "living_sofa")["device"])

    # ------------------------------------------------------------------ 3D AI 服务与任务
    def test_ai_providers_api(self):
        st, d = jreq("GET", "/api/ai/providers")
        self.assertEqual(st, 200)
        by = {p["id"]: p for p in d["providers"]}
        self.assertEqual(set(by), {"builtin", "mock_mcp", "custom_mcp"})
        self.assertTrue(by["builtin"]["enabled"])
        self.assertTrue(by["mock_mcp"]["enabled"])
        self.assertEqual(by["mock_mcp"]["config"]["endpoint"], self.mock.endpoint)
        st, r = jreq("POST", "/api/ai/providers/builtin/test", json_body={})
        self.assertEqual(st, 200)
        self.assertTrue(r["ok"])
        st, r = jreq("POST", "/api/ai/providers/mock_mcp/test", json_body={"config": {"endpoint": self.mock.endpoint}})
        self.assertEqual(st, 200)
        self.assertTrue(r["ok"], r["message"])
        self.assertIn("homelens-mock-3d-mcp", r["message"])
        st, r = jreq("POST", "/api/ai/providers/custom_mcp/test", json_body={"config": {"endpoint": "ftp://x"}})
        self.assertEqual(st, 200)
        self.assertFalse(r["ok"])
        st, obj = jreq("POST", "/api/ai/providers/custom_mcp", json_body={"config": {"endpoint": "ftp://x"}, "enabled": True})
        self.assertEqual(st, 400)
        st, obj = jreq("POST", "/api/ai/providers/nope", json_body={"enabled": True})
        self.assertEqual(st, 404)
        st, obj = jreq("POST", "/api/ai/providers/mock_mcp", json_body={"enabled": "no"})
        self.assertEqual(st, 400)
        # 启用自定义 MCP（指向本地 Mock 服务），验证密钥不回显
        st, r = jreq("POST", "/api/ai/providers/custom_mcp", json_body={"enabled": True, "config": {"label": "测试 3D MCP", "endpoint": self.mock.endpoint, "token": "tok-secret", "tool": "generate_object", "vision_tool": "analyze_walkthrough"}})
        self.assertEqual(st, 200, r)
        p = r["provider"]
        self.assertEqual(p["name"], "测试 3D MCP")
        self.assertEqual(p["config"]["token"], "")
        self.assertIn("token", p["secrets_set"])
        st, r2 = jreq("POST", "/api/ai/providers/custom_mcp", json_body={"config": {"token": "", "label": "测试 3D MCP"}})
        self.assertEqual(st, 200)
        self.assertIn("token", r2["provider"]["secrets_set"])
        jreq("POST", "/api/ai/providers/custom_mcp", json_body={"enabled": False})

    def _run_job(self, create_path, body, timeout=40):
        st, obj = jreq("POST", create_path, json_body=body, timeout=10)
        self.assertEqual(st, 202, obj)
        self.assertTrue(obj["ok"])
        job_id = obj["job"]["id"]
        done = wait_until(lambda: (lambda r: r if r["status"] in ("done", "failed") else None)(jreq("GET", f"/api/ai/jobs/{job_id}")[1]), timeout=timeout, interval=0.15)
        self.assertTrue(done, "任务未在超时内结束")
        return done

    def test_jobs_demo_scan_import_and_errors(self):
        # 1) 内置生成器 demo
        job = self._run_job("/api/ai/jobs", {"kind": "demo", "provider": "builtin"})
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["step"], "done")
        self.assertEqual(job["progress"], 100)
        r = job["result"]
        self.assertEqual((r["rooms"], r["items"], r["area_m2"]), (5, 23, 63.0))
        self.assertTrue(r["importable"])
        self.assertNotIn("zip_path", r)
        st, hdrs, png = req("GET", r["preview_url"])
        self.assertEqual(st, 200)
        self.assertTrue(png.startswith(b"\x89PNG"))
        st, hdrs, pkg = req("GET", r["package_url"])
        self.assertEqual(st, 200)
        self.assertIn("application/zip", hdrs.get("Content-Type", ""))
        self.assertEqual(len(validate_zip_bytes(pkg)["items"]), 23)
        # 通过 job_id 导入
        st, imp = jreq("POST", f"/api/ai/jobs/{job['id']}/import", json_body={})
        self.assertEqual(st, 200, imp)
        self.assertEqual(imp["house"]["stats"]["rooms"], 5)
        self.assertEqual(imp["house"]["manifest"]["source"], "demo")
        # 通过原始 zip 导入（覆盖当前户型）
        st, imp2 = jreq("POST", "/api/house/import", raw=pkg, headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 200, imp2)
        st, obj = jreq("POST", "/api/house/import", json_body={"job_id": "job-nope"})
        self.assertEqual(st, 404)

        # 2) Mock 3D MCP（真实 MCP 调用）+ scan
        scan = example_scan_payload()
        scan.pop("walls", None)
        scan["name"] = "扫描测试户型"
        job2 = self._run_job("/api/ai/jobs", {"kind": "scan", "provider": "mock_mcp", "payload": scan}, timeout=60)
        self.assertEqual(job2["status"], "done", job2.get("error"))
        r2 = job2["result"]
        self.assertEqual(r2["source"], "scan")
        self.assertEqual(r2["name"], "扫描测试户型")
        self.assertEqual((r2["rooms"], r2["items"]), (5, 23))
        self.assertEqual(r2["generator"]["mode"], "mcp")
        self.assertEqual(r2["generator"]["provider"], "mock_mcp")
        st, _, pkg2 = req("GET", r2["package_url"])
        self.assertEqual(st, 200)
        parsed2 = validate_zip_bytes(pkg2)
        self.assertEqual(parsed2["manifest"]["generator"]["mode"], "mcp")
        self.assertEqual(parsed2["manifest"]["generator"]["provider"], "mock_mcp")

        # 3) 任务列表 & 查询
        st, jobs = jreq("GET", "/api/ai/jobs")
        self.assertEqual(st, 200)
        ids = [j["id"] for j in jobs["jobs"]]
        self.assertIn(job["id"], ids)
        self.assertIn(job2["id"], ids)
        st, obj = jreq("GET", "/api/ai/jobs/job-nope")
        self.assertEqual(st, 404)
        st, obj = jreq("POST", "/api/ai/jobs/job-nope/import", json_body={})
        self.assertEqual(st, 404)

        # 4) 错误输入
        st, obj = jreq("POST", "/api/ai/jobs", json_body={"kind": "bogus", "provider": "builtin"})
        self.assertEqual(st, 400)
        st, obj = jreq("POST", "/api/ai/jobs", json_body={"kind": "demo", "provider": "nope"})
        self.assertEqual(st, 400)
        st, obj = jreq("POST", "/api/ai/jobs", json_body={"kind": "scan", "provider": "builtin", "payload": {"rooms": []}})
        self.assertEqual(st, 202)
        bad = wait_until(lambda: (lambda r: r if r["status"] in ("done", "failed") else None)(jreq("GET", f"/api/ai/jobs/{obj['job']['id']}")[1]), timeout=15)
        self.assertEqual(bad["status"], "failed")
        self.assertTrue(bad["error"])
        st, obj = jreq("POST", "/api/ai/jobs", json_body={"kind": "demo", "provider": "custom_mcp"})
        self.assertEqual(st, 400)
        self.assertIn("未启用", obj["error"])

    def test_video_upload_endpoint(self):
        # 非 video 的 upload 被拒绝
        st, obj = jreq("POST", "/api/ai/jobs/upload?kind=scan&provider=builtin", raw=b"abc", headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(st, 400)
        # 上传损坏视频：创建 202，任务快速失败且错误可见
        st, obj = jreq("POST", "/api/ai/jobs/upload?kind=video&provider=builtin&filename=walk.mp4&name=" + quote("走位测试"), raw=b"not a real video" * 50, headers={"Content-Type": "application/octet-stream"}, timeout=15)
        self.assertEqual(st, 202, obj)
        job_id = obj["job"]["id"]
        done = wait_until(lambda: (lambda r: r if r["status"] in ("done", "failed") else None)(jreq("GET", f"/api/ai/jobs/{job_id}")[1]), timeout=30, interval=0.15)
        self.assertIsNotNone(done)
        self.assertEqual(done["status"], "failed")
        self.assertTrue(done["error"])
        self.assertTrue(any(l["level"] == "error" for l in done["logs"]))

    def test_sse_hello_stream(self):
        r = urllib.request.Request(BASE + "/api/events", headers={"Accept": "text/event-stream"})
        resp = urllib.request.urlopen(r, timeout=10)
        try:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.headers.get("Content-Type", ""))
            chunks = b""
            deadline = time.time() + 5
            while time.time() < deadline:
                line = resp.readline()
                if not line:
                    break
                chunks += line
                if b"data:" in chunks and chunks.endswith(b"\n\n"):
                    break
            self.assertIn(b"event: hello", chunks)
            self.assertIn(b'"type": "hello"', chunks)
            self.assertIn(b'"version"', chunks)
        finally:
            resp.close()


if __name__ == "__main__":
    unittest.main()