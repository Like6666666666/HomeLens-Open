"""3D AI 链路测试：MCP 客户端 + Mock 3D MCP Server、AI3DService、JobManager（demo/scan/video）。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import free_tcp_port  # noqa: E402
from homelens.ai.mcp_client import MCPClient, MCPError, MCPToolError  # noqa: E402
from homelens.ai.mock_mcp_server import MockMCP3DServer, SERVER_NAME  # noqa: E402
from homelens.ai.pipeline import JobManager  # noqa: E402
from homelens.ai.providers import AI3DService  # noqa: E402
from homelens.core import EventBus, Store  # noqa: E402
from homelens.twin3d.glb import inspect_glb  # noqa: E402
from homelens.twin3d.sample import example_scan_payload  # noqa: E402


class MockMCPAndClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_tcp_port()
        cls.server = MockMCP3DServer("127.0.0.1", cls.port)
        cls.server.start()
        cls.endpoint = cls.server.endpoint

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def test_test_connection_and_tools(self):
        c = MCPClient(self.endpoint, timeout=10)
        try:
            info = c.test_connection()
            self.assertEqual(info["server_info"]["name"], SERVER_NAME)
            self.assertEqual(info["protocol_version"], "2025-03-26")
            self.assertEqual(sorted(info["tools"]), ["analyze_walkthrough", "generate_object"])
            self.assertTrue(c.session_id)
            tools = c.list_tools()
            self.assertEqual(len(tools), 2)
            self.assertTrue(any(t["name"] == "generate_object" and "inputSchema" in t for t in tools))
        finally:
            c.close()

    def test_call_generate_object_and_decode(self):
        c = MCPClient(self.endpoint, timeout=20)
        try:
            res = c.call_tool("generate_object", {"category": "sofa", "label": "沙发", "size": [2.2, 0.85, 0.95], "views": ["front", "side"]})
            self.assertEqual(res["format"], "glb")
            self.assertEqual(res["generator"], SERVER_NAME)
            self.assertEqual(res["views_used"], 2)
            self.assertEqual(res["size"], [2.2, 0.85, 0.95])
            data = MCPClient.decode_glb_result(res)
            info = inspect_glb(data)
            self.assertEqual(info["triangles"], res["triangles"])
            self.assertGreater(info["triangles"], 0)
            # 非法 size 回落默认尺寸
            res2 = c.call_tool("generate_object", {"category": "fridge", "size": [0, -1, 999]})
            self.assertGreater(len(MCPClient.decode_glb_result(res2)), 500)
            # 缺参数 → 工具错误
            with self.assertRaises(MCPToolError):
                c.call_tool("generate_object", {"label": "无类别"})
            # 不存在的工具 → 错误
            with self.assertRaises(MCPError):
                c.call_tool("no_such_tool", {})
        finally:
            c.close()

    def test_call_analyze_walkthrough(self):
        c = MCPClient(self.endpoint, timeout=20)
        try:
            res = c.call_tool("analyze_walkthrough", {"frames": ["frame_01.jpg", "frame_02.jpg"], "name": "测试户型", "rooms_hint": 5})
            self.assertEqual(res["name"], "测试户型")
            self.assertEqual(len(res["rooms"]), 5)
            self.assertEqual(len(res["objects"]), 23)
            self.assertEqual(res["recognition"]["mode"], "demo")
            self.assertEqual(res["recognition"]["frames_used"], 2)
            with self.assertRaises(MCPToolError):
                c.call_tool("analyze_walkthrough", {"frames": []})
        finally:
            c.close()

    def test_client_errors(self):
        with self.assertRaises(MCPError):
            MCPClient("ftp://bad")
        # 不可达端口
        c = MCPClient(f"http://127.0.0.1:{free_tcp_port()}/mcp", timeout=2)
        with self.assertRaises(MCPError):
            c.test_connection()
        with self.assertRaises(MCPError):
            MCPClient.decode_glb_result({"foo": "bar"})


class AI3DServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homelens-ai-")
        self.store = Store(self.tmp.name)
        self.bus = EventBus()
        self.port = free_tcp_port()
        self.server = MockMCP3DServer("127.0.0.1", self.port)
        self.server.start()
        self.ai = AI3DService(self.store, self.bus, start_mock=False)
        self.ai.set_provider("mock_mcp", config={"endpoint": self.server.endpoint, "auto_start": False})

    def tearDown(self):
        self.ai.stop()
        self.server.stop()
        self.tmp.cleanup()

    def test_defaults_and_status(self):
        ps = {p["id"]: p for p in self.ai.list_providers()}
        self.assertEqual(set(ps), {"builtin", "mock_mcp", "custom_mcp"})
        self.assertTrue(ps["builtin"]["enabled"])
        self.assertEqual(ps["builtin"]["status"], "ready")
        self.assertTrue(ps["mock_mcp"]["enabled"])
        self.assertEqual(ps["mock_mcp"]["status"], "ready")
        self.assertFalse(ps["custom_mcp"]["enabled"])
        self.assertEqual(ps["custom_mcp"]["status"], "disabled")
        self.assertEqual(ps["builtin"]["fields"], [])
        with self.assertRaises(KeyError):
            self.ai.get_provider("nope")

    def test_test_provider(self):
        r = self.ai.test_provider("builtin")
        self.assertTrue(r["ok"])
        self.assertIn("内置", r["message"])
        r = self.ai.test_provider("mock_mcp")
        self.assertTrue(r["ok"], r["message"])
        self.assertIn(SERVER_NAME, r["message"])
        self.assertEqual(r["details"]["tools"], ["generate_object", "analyze_walkthrough"])
        # 工具名不匹配
        r = self.ai.test_provider("custom_mcp", {"endpoint": self.server.endpoint, "tool": "make_mesh"})
        self.assertFalse(r["ok"])
        self.assertIn("generate_object", r["message"])
        # endpoint 非法 / 不可达
        r = self.ai.test_provider("custom_mcp", {"endpoint": "ftp://x"})
        self.assertFalse(r["ok"])
        self.assertIn("Endpoint", r["message"])
        r = self.ai.test_provider("custom_mcp", {"endpoint": f"http://127.0.0.1:{free_tcp_port()}/mcp"})
        self.assertFalse(r["ok"])
        self.assertIn("MCP 连接失败", r["message"])
        r = self.ai.test_provider("nope")
        self.assertFalse(r["ok"])

    def test_set_provider_secrets_and_validation(self):
        with self.assertRaises(ValueError):
            self.ai.set_provider("custom_mcp", enabled=True, config={"endpoint": "ftp://bad"})
        with self.assertRaises(KeyError):
            self.ai.set_provider("nope", enabled=True)
        q = self.bus.subscribe()
        p = self.ai.set_provider("custom_mcp", enabled=True, config={"label": "我的 3D 服务", "endpoint": self.server.endpoint, "token": "secret-token", "tool": "generate_object", "vision_tool": "analyze_walkthrough"})
        self.assertTrue(p["enabled"])
        self.assertEqual(p["name"], "我的 3D 服务")
        self.assertEqual(p["config"]["token"], "")
        self.assertIn("token", p["secrets_set"])
        saved = self.store.load_config()["ai_providers"]["custom_mcp"]["config"]
        self.assertEqual(saved["token"], "secret-token")
        # 留空不改密钥
        self.ai.set_provider("custom_mcp", config={"token": "", "label": "改名"})
        self.assertEqual(self.store.load_config()["ai_providers"]["custom_mcp"]["config"]["token"], "secret-token")
        events = []
        while not q.empty():
            events.append(q.get_nowait()["type"])
        self.assertIn("providers_changed", events)
        self.bus.unsubscribe(q)
        # 自定义 MCP 真实跑通物体生成与视频理解
        data, meta = self.ai.generate_object_bytes("custom_mcp", {"category": "chair", "label": "餐椅", "size": [0.5, 0.9, 0.5]})
        self.assertGreater(meta["triangles"], 0)
        self.assertGreater(len(data), 500)
        res = self.ai.analyze_walkthrough("custom_mcp", ["a.jpg"], name="自定义")
        self.assertEqual(len(res["rooms"]), 5)
        # 工具返回中自带 recognition（Mock 识别器声明为 demo 模式），适配层保留并补全
        self.assertEqual(res["recognition"]["mode"], "demo")
        self.assertEqual(res["recognition"]["tool"], "analyze_walkthrough")
        self.assertEqual(res["recognition"]["provider"], SERVER_NAME)
        self.assertEqual(res["recognition"]["frames_used"], 1)

    def test_analyze_requires_vision_tool_and_generate_requires_enabled(self):
        self.ai.set_provider("custom_mcp", enabled=True, config={"endpoint": self.server.endpoint, "tool": "generate_object", "vision_tool": ""})
        with self.assertRaises(MCPError) as cm:
            self.ai.analyze_walkthrough("custom_mcp", ["a.jpg"])
        self.assertIn("视频理解工具", str(cm.exception))
        self.ai.set_provider("custom_mcp", enabled=False)
        with self.assertRaises(MCPError) as cm:
            self.ai.generate_object_bytes("custom_mcp", {"category": "chair", "label": "餐椅", "size": [0.5, 0.9, 0.5]})
        self.assertIn("未启用", str(cm.exception))

    def test_builtin_and_mock_generation(self):
        data, meta = self.ai.generate_object_bytes("builtin", {"category": "sofa", "label": "沙发", "size": [2.2, 0.85, 0.95]})
        self.assertEqual(meta["generator"], "builtin")
        self.assertGreater(inspect_glb(data)["triangles"], 0)
        data2, meta2 = self.ai.generate_object_bytes("mock_mcp", {"category": "sofa", "label": "沙发", "size": [2.2, 0.85, 0.95]})
        self.assertEqual(meta2["tool"], "generate_object")
        self.assertEqual(meta2["generator"], SERVER_NAME)
        self.assertEqual(meta2["triangles"], inspect_glb(data2)["triangles"])
        res = self.ai.analyze_walkthrough("builtin", ["f1.jpg", "f2.jpg"])
        self.assertEqual(res["recognition"]["mode"], "demo")
        self.assertEqual(len(res["rooms"]), 5)


class JobManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homelens-jobs-")
        self.store = Store(self.tmp.name)
        self.bus = EventBus()
        self.port = free_tcp_port()
        self.server = MockMCP3DServer("127.0.0.1", self.port)
        self.server.start()
        self.ai = AI3DService(self.store, self.bus, start_mock=False)
        self.ai.set_provider("mock_mcp", config={"endpoint": self.server.endpoint, "auto_start": False})
        self.jobs = JobManager(self.store, self.ai, self.bus)

    def tearDown(self):
        self.ai.stop()
        self.server.stop()
        self.tmp.cleanup()

    def _zip_files(self, job):
        p = self.jobs.get_zip_path(job["id"])
        self.assertIsNotNone(p)
        with zipfile.ZipFile(p) as zf:
            manifest = json.loads(zf.read("manifest.json").decode())
            return zf.namelist(), manifest

    def test_demo_builtin_pipeline(self):
        job = self.jobs.create_demo_job("builtin", run_async=False)
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["progress"], 100)
        r = job["result"]
        self.assertEqual((r["rooms"], r["items"], r["area_m2"], r["source"]), (5, 23, 63.0, "demo"))
        self.assertEqual(r["generator"]["mode"], "procedural")
        self.assertTrue(r["importable"])
        self.assertEqual(r["preview_url"], f"/api/ai/jobs/{job['id']}/preview")
        self.assertIn("校验通过", " ".join(l["text"] for l in job["logs"]))
        self.assertIsNotNone(self.jobs.get_preview_path(job["id"]))
        names, manifest = self._zip_files(job)
        self.assertEqual(manifest["schema_version"], "house_v1")
        self.assertEqual(manifest["generator"]["provider"], "builtin")
        self.assertEqual(manifest["stats"], {"rooms": 5, "items": 23})
        self.assertIn("preview.png", names)
        self.assertNotIn("house.json", names)

    def test_demo_mock_mcp_pipeline(self):
        job = self.jobs.create_demo_job("mock_mcp", run_async=False)
        self.assertEqual(job["status"], "done", job.get("error"))
        r = job["result"]
        self.assertEqual((r["rooms"], r["items"]), (5, 23))
        self.assertEqual(r["generator"]["mode"], "mcp")
        self.assertEqual(r["generator"]["provider"], "mock_mcp")
        self.assertEqual(r["generator"]["tool"], "generate_object")
        self.assertGreater(r["generator"]["stats"]["triangles"], 0)
        names, manifest = self._zip_files(job)
        self.assertEqual(manifest["generator"]["mode"], "mcp")
        self.assertEqual(manifest["generator"]["endpoint"], self.server.endpoint)
        self.assertTrue(any(l["text"].startswith("模型生成进度 23/23") for l in job["logs"]))

    def test_scan_pipeline_without_walls(self):
        payload = example_scan_payload()
        payload.pop("walls", None)
        job = self.jobs.create_scan_job(payload, "builtin", run_async=False)
        self.assertEqual(job["status"], "done", job.get("error"))
        r = job["result"]
        self.assertEqual(r["source"], "scan")
        self.assertEqual((r["rooms"], r["items"]), (5, 23))
        self.assertEqual(r["name"], payload["name"])
        names, manifest = self._zip_files(job)
        self.assertEqual(manifest["source"], "scan")
        self.assertTrue(any(l["level"] == "warn" and "外墙" in l["text"] for l in job["logs"]))
        self.assertIn("floorplan.json", names)
        # 完整带墙体的扫描数据
        job2 = self.jobs.create_scan_job(example_scan_payload(), "mock_mcp", run_async=False)
        self.assertEqual(job2["status"], "done", job2.get("error"))
        self.assertFalse(any("外墙" in l["text"] for l in job2["logs"]))

    def test_scan_invalid_inputs(self):
        with self.assertRaises(ValueError):
            self.jobs.create_scan_job("not a dict", "builtin", run_async=False)
        j = self.jobs.create_scan_job({}, "builtin", run_async=False)
        self.assertEqual(j["status"], "failed")
        self.assertIn("rooms", j["error"])
        bad = example_scan_payload()
        bad["objects"][0]["room_id"] = "not_a_room"
        j = self.jobs.create_scan_job(bad, "builtin", run_async=False)
        self.assertEqual(j["status"], "failed")
        self.assertIn("不存在的房间", j["error"])
        # 户型非法（多边形退化）也会在校验阶段失败而不是崩溃
        bad2 = example_scan_payload()
        bad2["rooms"][0]["polygon"] = [[0, 0], [1, 1]]
        j = self.jobs.create_scan_job(bad2, "builtin", run_async=False)
        self.assertEqual(j["status"], "failed")
        self.assertTrue(j["error"])

    def test_unknown_disabled_provider_rejected(self):
        with self.assertRaises(ValueError):
            self.jobs.create_demo_job("nope", run_async=False)
        with self.assertRaises(ValueError):
            self.jobs.create_demo_job("custom_mcp", run_async=False)
        self.assertTrue(self.ai.test_provider("nope")["ok"] is False)

    def test_public_job_and_persistence_recovery(self):
        job = self.jobs.create_demo_job("builtin", run_async=False)
        pub = self.jobs.public_job(self.jobs.get_job(job["id"]))
        self.assertNotIn("zip_path", pub["result"])
        self.assertIn("package_url", pub["result"])
        listed = self.jobs.list_jobs()
        self.assertEqual(listed[0]["id"], job["id"])
        self.assertIsNone(self.jobs.public_job(self.jobs.get_job("job-nope")))
        self.assertIsNone(self.jobs.get_zip_path("job-nope"))
        # 模拟重启：新 JobManager 能恢复历史任务
        jobs2 = JobManager(self.store, self.ai, self.bus)
        restored = jobs2.get_job(job["id"])
        self.assertIsNotNone(restored)
        self.assertEqual(restored["status"], "done")
        # 模拟上次中断的任务：被标记为 failed
        stuck_id = "job-0101-000000-dead"
        d = self.store.new_job_dir(stuck_id)
        self.store.write_json(d / "job.json", {"id": stuck_id, "kind": "demo", "provider": "builtin", "provider_name": "x", "status": "running", "progress": 40, "step": "generating_objects", "message": "生成中", "logs": [], "error": "", "meta": {}, "result": None, "created_at": time.time(), "updated_at": time.time()})
        jobs3 = JobManager(self.store, self.ai, self.bus)
        recovered = jobs3.get_job(stuck_id)
        self.assertEqual(recovered["status"], "failed")
        self.assertIn("服务重启", recovered["error"])
        self.assertIsNone(jobs3.get_zip_path(stuck_id))

    def test_events_emitted(self):
        q = self.bus.subscribe()
        job = self.jobs.create_demo_job("builtin", run_async=True)
        done = self.jobs.wait_for(job["id"], timeout=15)
        self.assertEqual(done["status"], "done")
        types = []
        while not q.empty():
            ev = q.get_nowait()
            types.append((ev["type"], ev["data"].get("status")))
        self.bus.unsubscribe(q)
        self.assertIn(("job_updated", "queued"), types)
        self.assertIn(("job_updated", "done"), types)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 ffmpeg/ffprobe")
    def test_video_pipeline_builtin_and_failure_case(self):
        vid = Path(self.tmp.name) / "walk.mp4"
        proc = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=4.2:size=320x240:rate=10",
                               "-pix_fmt", "yuv420p", "-c:v", "libx264", str(vid)], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        raw = vid.read_bytes()
        with self.assertRaises(ValueError):
            self.jobs.create_video_job(b"", "empty.mp4", "builtin", run_async=False)
        job = self.jobs.create_video_job(raw, "walk.mp4", "builtin", name="走位视频测试", run_async=False)
        self.assertEqual(job["status"], "done", job.get("error"))
        r = job["result"]
        self.assertEqual(r["source"], "video")
        self.assertEqual(r["name"], "走位视频测试")
        self.assertEqual(r["video"]["frames"], 2)
        self.assertEqual(r["video"]["width"], 320)
        self.assertEqual(r["video"]["height"], 240)
        self.assertEqual(r["video"]["duration"], 4.2)
        self.assertEqual(r["recognition"]["mode"], "demo")
        self.assertEqual(r["recognition"]["frames_used"], 2)
        self.assertEqual((r["rooms"], r["items"]), (5, 23))
        names, manifest = self._zip_files(job)
        self.assertEqual(manifest["source"], "video")
        self.assertEqual(manifest["recognition"]["mode"], "demo")
        self.assertEqual(manifest["video"]["frames"], 2)
        frames_dir = self.store.jobs_dir / job["id"] / "frames"
        self.assertEqual(len(list(frames_dir.glob("frame_*.jpg"))), 2)
        self.assertTrue(any(l["level"] == "warn" and "演示识别器" in l["text"] for l in job["logs"]))

        # 自定义 MCP 未配置 vision_tool → 任务失败且提示清晰
        self.ai.set_provider("custom_mcp", enabled=True, config={"endpoint": self.server.endpoint, "tool": "generate_object", "vision_tool": ""})
        job2 = self.jobs.create_video_job(raw, "walk.mp4", "custom_mcp", run_async=False)
        self.assertEqual(job2["status"], "failed")
        self.assertIn("视频理解工具", job2["error"])

        # 损坏视频 → 失败但不崩溃
        job3 = self.jobs.create_video_job(b"not a real video file" * 20, "broken.mp4", "builtin", run_async=False)
        self.assertEqual(job3["status"], "failed")
        self.assertTrue(job3["error"])


if __name__ == "__main__":
    unittest.main()