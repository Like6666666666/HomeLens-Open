"""内嵌 PowerLens（电脑功耗 / 性能）测试：PowerService、PowerLens 适配器内嵌节点、HTTP API 与降级。"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import FakeHTTP, free_tcp_port, wait_until  # noqa: E402
from homelens.adapters.base import AdapterContext  # noqa: E402
from homelens.adapters.powerlens import PowerLensAdapter  # noqa: E402
from homelens.powerlens.service import PowerService  # noqa: E402
from homelens.server import create_server  # noqa: E402

BASE = ""


def req(method, path, *, json_body=None, timeout=20):
    hdrs = {}
    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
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
        obj = {"_raw": body[:200].decode("utf-8", "replace")}
    return status, obj


class PowerServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="homelens-pw-svc-")
        cls.svc = PowerService(cls.tmp.name, interval=0.5, lan=False)
        assert cls.svc.available, cls.svc.error
        cls.svc.start()
        assert cls.svc.wait_ready(4.0), "PowerService 首帧未就绪"

    @classmethod
    def tearDownClass(cls):
        cls.svc.stop()
        cls.tmp.cleanup()

    def test_snapshot_core_fields(self):
        snap = self.svc.snapshot()
        self.assertIsInstance(snap.get("ts"), (int, float))
        power = snap["power"]
        self.assertGreater(power["total_w"], 0)
        self.assertIn(power["mode"], ("measured", "hybrid", "estimated"))
        self.assertGreaterEqual(power["total_w"], 0)
        self.assertIsNotNone(snap["cpu"]["percent"])
        self.assertGreater(snap["memory"]["percent"], 0)
        self.assertIn("host", snap)
        self.assertTrue(snap["host"].get("name"))
        self.assertIsInstance(snap.get("processes", {}).get("count"), int)

    def test_info_reports_embedded(self):
        info = self.svc.info()
        self.assertTrue(info["available"])
        self.assertTrue(info["embedded"])
        self.assertEqual(info["app"], "PowerLens")
        self.assertEqual(info.get("home_app"), "HomeLens")
        self.assertFalse(info["lan_enabled"])
        self.assertTrue(info.get("node_id"))

    def test_history_and_interval(self):
        before = self.svc.history()["count"]
        self.assertGreaterEqual(before, 1)
        n = self.svc.set_interval(1.0)
        self.assertAlmostEqual(n, 1.0, places=3)
        pt = self.svc.history()["points"][0]
        for key in ("ts", "cpu", "mem", "power", "net_down", "net_up"):
            self.assertIn(key, pt)
        ok = wait_until(lambda: self.svc.history()["count"] > before, timeout=4)
        self.assertTrue(ok)
        self.assertEqual(self.svc.history(limit=1)["count"], 1)
        with self.assertRaises(ValueError):
            self.svc.set_interval("abc")
        self.svc.set_interval(0.5)

    def test_cluster_includes_self(self):
        c = self.svc.cluster()
        self.assertTrue(c["devices"])
        self_dev = [d for d in c["devices"] if d.get("is_self")]
        self.assertEqual(len(self_dev), 1)
        self.assertGreater(self_dev[0]["power_w"], 0)
        self.assertGreater(c["summary"]["power_total_w"], 0)
        self.assertEqual(c["summary"]["devices_online"], 1)

    def test_local_device_snapshot(self):
        snap, meta = self.svc.local_device_snapshot()
        self.assertIsInstance(snap, dict)
        self.assertTrue(meta.get("node_id"))
        self.assertTrue(meta.get("name"))


class PowerLensAdapterEmbeddedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="homelens-pw-ad-")
        cls.svc = PowerService(cls.tmp.name, interval=0.5, lan=False)
        cls.svc.start()
        cls.svc.wait_ready(4.0)

    @classmethod
    def tearDownClass(cls):
        cls.svc.stop()
        cls.tmp.cleanup()

    def test_embedded_local_node(self):
        ctx = AdapterContext(self.tmp.name, services={"power": self.svc})
        ad = PowerLensAdapter({}, ctx)
        ok, msg = ad.test()
        self.assertTrue(ok, msg)
        self.assertIn("本机内嵌节点", msg)
        self.assertIn("1 个节点", msg)
        self.assertTrue(ad.status_detail()["embedded_local"])
        devs = ad.poll()
        self.assertEqual(len(devs), 1)
        dev = devs[0]
        self.assertEqual(dev.platform, "powerlens")
        self.assertEqual(dev.category, "computer")
        self.assertTrue(dev.name.startswith("本机电脑 · "))
        self.assertGreater(dev.state["power_w"], 0)
        self.assertTrue(dev.vendor_extras["embedded"])
        self.assertIn(dev.vendor_extras["power_fidelity"], ("measured", "hybrid", "estimated"))
        self.assertIn("power_w", dev.capabilities)
        with self.assertRaises(ValueError):
            ad.execute(dev, "power_w", 1)

    def test_without_service_degrades_to_empty(self):
        ad = PowerLensAdapter({}, AdapterContext(self.tmp.name))
        self.assertFalse(ad.status_detail()["embedded_local"])
        self.assertEqual(ad.poll(), [])
        ok, msg = ad.test()
        self.assertFalse(ok)
        self.assertIn("未发现", msg)

    def test_remote_node_field_mapping(self):
        snap = {
            "node_id": "node-remote-1", "ts": 1700000000,
            "host": {"name": "卧室台式机", "platform": "Windows 11"},
            "power": {"total_w": 123.45, "mode": "estimated", "fidelity": "measured"},
            "cpu": {"percent": 42.0, "temp_c": 61.5},
            "memory": {"percent": 55.0},
            "gpu": {"util_percent": 12.0},
            "network": {"down_mbps": 3.5, "up_mbps": 0.8},
        }

        def respond(method, path, headers, body):
            if path == "/api/snapshot":
                return 200, snap, "application/json"
            if path == "/api/info":
                return 200, {"app": "PowerLens", "version": "0.1.0", "node_id": "node-remote-1"}, "application/json"
            return 404, {"error": "nope"}, "application/json"

        fake = FakeHTTP(respond)
        try:
            cfg = {"hosts": f"127.0.0.1:{fake.port}"}
            ad = PowerLensAdapter(cfg, AdapterContext(self.tmp.name))
            devs = ad.poll()
            self.assertEqual(len(devs), 1)
            dev = devs[0]
            self.assertEqual(dev.id, "powerlens:node-remote-1")
            self.assertEqual(dev.name, "卧室台式机")
            self.assertEqual(dev.model, "Windows 11")
            self.assertAlmostEqual(dev.state["power_w"], 123.45)
            self.assertEqual(dev.state["temperature"], 61.5)
            self.assertEqual(dev.vendor_extras["net_down_mbps"], 3.5)
            self.assertEqual(dev.vendor_extras["net_up_mbps"], 0.8)
            # mode 优先于 fidelity
            self.assertEqual(dev.vendor_extras["power_fidelity"], "estimated")
        finally:
            fake.close()


class ServerPowerLensTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global BASE
        cls.tmp = tempfile.TemporaryDirectory(prefix="homelens-pw-srv-")
        cls.port = free_tcp_port()
        cls.srv = create_server("127.0.0.1", cls.port, cls.tmp.name, start_mock=False, auto_start=True,
                                poll_interval=0.15, start_powerlens=True, powerlens_lan=False, powerlens_interval=0.5)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()
        BASE = f"http://127.0.0.1:{cls.port}"
        assert wait_until(lambda: jreq("GET", "/api/devices")[1].get("summary", {}).get("total") == 12, timeout=6)
        assert wait_until(lambda: jreq("GET", "/api/powerlens/snapshot")[0] == 200, timeout=6)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.srv.shutdown()
        finally:
            cls.srv.server_close()
        cls.thread.join(timeout=3)
        cls.tmp.cleanup()

    def test_health_flags(self):
        st, h = jreq("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(h["powerlens_available"])
        self.assertTrue(h["powerlens_embedded"])
        self.assertEqual(h["devices"], 12)
        self.assertEqual(h["platforms_enabled"], ["demo"])

    def test_snapshot_and_compat_aliases(self):
        st, snap = jreq("GET", "/api/powerlens/snapshot")
        self.assertEqual(st, 200)
        self.assertGreater(snap["power"]["total_w"], 0)
        st, alias = jreq("GET", "/api/snapshot")
        self.assertEqual(st, 200)
        self.assertIn("power", alias)
        st, info = jreq("GET", "/api/powerlens/info")
        self.assertEqual(st, 200)
        self.assertTrue(info["available"] and info["embedded"])
        self.assertEqual(info["app"], "PowerLens")
        st, info2 = jreq("GET", "/api/info")
        self.assertEqual(st, 200)
        self.assertEqual(info2["app"], "PowerLens")
        self.assertAlmostEqual(info2["interval"], 0.5, places=3)
        self.assertFalse(info2["lan_enabled"])

    def test_history_and_interval(self):
        ok = wait_until(lambda: jreq("GET", "/api/powerlens/history")[1].get("count", 0) >= 2, timeout=4)
        self.assertTrue(ok)
        st, h = jreq("GET", "/api/powerlens/history?limit=1")
        self.assertEqual(st, 200)
        self.assertEqual(h["count"], 1)
        st, r = jreq("POST", "/api/powerlens/interval", json_body={"interval": 1.0})
        self.assertEqual(st, 200)
        self.assertAlmostEqual(r["interval"], 1.0, places=3)
        self.assertAlmostEqual(jreq("GET", "/api/powerlens/info")[1]["interval"], 1.0, places=3)
        st, _ = jreq("POST", "/api/powerlens/interval", json_body={"interval": "abc"})
        self.assertEqual(st, 400)
        jreq("POST", "/api/powerlens/interval", json_body={"interval": 0.5})

    def test_cluster_and_scan_validation(self):
        st, c = jreq("GET", "/api/powerlens/cluster")
        self.assertEqual(st, 200)
        self.assertEqual(len(c["devices"]), 1)
        self.assertTrue(c["devices"][0]["is_self"])
        self.assertGreater(c["summary"]["power_total_w"], 0)
        st, r = jreq("POST", "/api/powerlens/scan", json_body={"cidr": "not-a-cidr"})
        self.assertEqual(st, 400)
        self.assertFalse(r.get("ok", True))

    def test_peers_add_and_remove(self):
        st, r = jreq("POST", "/api/powerlens/peers", json_body={"address": "203.0.113.9:9999"})
        self.assertEqual(st, 200, r)
        self.assertTrue(r.get("ok"))
        st, c = jreq("GET", "/api/powerlens/cluster")
        peers = c.get("peers") or []
        peer = next((p for p in peers if "203.0.113.9" in json.dumps(p)), None)
        self.assertIsNotNone(peer, peers)
        key = peer.get("key") or peer.get("id") or "203.0.113.9:9999"
        st, r2 = jreq("DELETE", "/api/powerlens/peers", json_body={"key": key, "host": "203.0.113.9", "port": 9999})
        self.assertEqual(st, 200, r2)
        st, _ = jreq("DELETE", "/api/powerlens/peers", json_body={"key": key, "host": "203.0.113.9", "port": 9999})
        self.assertEqual(st, 404)
        st, _ = jreq("POST", "/api/powerlens/peers", json_body={"host": "::bad::", "port": "x"})
        self.assertEqual(st, 400)

    def test_sse_stream_emits_snapshot(self):
        with urllib.request.urlopen(BASE + "/api/powerlens/stream", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.headers.get("Content-Type", ""))
            payload = None
            for _ in range(30):
                line = resp.readline().decode("utf-8", "replace").strip()
                if line.startswith("data: "):
                    payload = json.loads(line[6:])
                    break
            self.assertIsInstance(payload, dict)
            self.assertIn("power", payload)
            self.assertGreater(payload["power"]["total_w"], 0)

    def test_enable_adapter_merges_local_node(self):
        st, r = jreq("POST", "/api/platforms/powerlens", json_body={"enabled": True, "config": {"discover": False}})
        self.assertEqual(st, 200, r)
        ok = wait_until(lambda: jreq("GET", "/api/devices")[1].get("summary", {}).get("total") == 13, timeout=6)
        self.assertTrue(ok, "启用 PowerLens 平台后设备数应为 12 + 1 本机节点")
        st, devs = jreq("GET", "/api/devices")
        local = [d for d in devs["devices"] if d["platform"] == "powerlens"]
        self.assertEqual(len(local), 1)
        self.assertTrue(local[0]["name"].startswith("本机电脑 · "))
        self.assertGreater(local[0]["state"]["power_w"], 0)
        self.assertGreater(devs["summary"]["power_w_total"], 2021.0)
        st, h = jreq("GET", "/api/health")
        self.assertIn("powerlens", h["platforms_enabled"])
        # 还原：关闭 powerlens 平台
        st, _ = jreq("POST", "/api/platforms/powerlens", json_body={"enabled": False})
        self.assertEqual(st, 200)
        ok = wait_until(lambda: jreq("GET", "/api/devices")[1].get("summary", {}).get("total") == 12, timeout=6)
        self.assertTrue(ok)


class ServerPowerLensDisabledTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global BASE
        cls.tmp = tempfile.TemporaryDirectory(prefix="homelens-pw-off-")
        cls.port = free_tcp_port()
        cls.srv = create_server("127.0.0.1", cls.port, cls.tmp.name, start_mock=False, auto_start=False,
                                start_powerlens=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()
        BASE = f"http://127.0.0.1:{cls.port}"
        assert wait_until(lambda: jreq("GET", "/api/health")[0] == 200, timeout=5)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.srv.shutdown()
        finally:
            cls.srv.server_close()
        cls.thread.join(timeout=3)
        cls.tmp.cleanup()

    def test_disabled_graceful(self):
        st, h = jreq("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertFalse(h["powerlens_available"])
        self.assertFalse(h["powerlens_embedded"])
        st, obj = jreq("GET", "/api/powerlens/snapshot")
        self.assertEqual(st, 503)
        st, info = jreq("GET", "/api/powerlens/info")
        self.assertEqual(st, 200)
        self.assertFalse(info["available"])
        self.assertEqual(info["app"], "PowerLens")
        st, c = jreq("GET", "/api/powerlens/cluster")
        self.assertEqual(st, 200)
        self.assertFalse(c["enabled"])
        self.assertEqual(c["devices"], [])
        st, _ = jreq("GET", "/api/powerlens/history")
        self.assertEqual(st, 503)
        st, _ = jreq("POST", "/api/powerlens/interval", json_body={"interval": 1})
        self.assertEqual(st, 503)
        st, _ = jreq("DELETE", "/api/powerlens/peers", json_body={"host": "1.2.3.4", "port": 8765})
        self.assertEqual(st, 503)


if __name__ == "__main__":
    unittest.main()
