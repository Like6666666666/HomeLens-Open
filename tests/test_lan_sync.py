"""局域网功耗上传同步（PowerSyncManager + /api/powerlens/sync/*）端到端测试。

用两个真实 HomeLens 服务实例（独立数据目录 / 端口）验证：
- 同网段发现（discover）能找到可接收上传的 HomeLens 主机；
- 添加目标 → 立即上传 → 接收端入库 → /api/cluster 设备表 / 总功耗 / 手机汇总 / 大肥鱼状态联动；
- 自动上传、目标持久化、接收数据持久化；
- 非法 payload、自身上传、无效协议被拒绝。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from homelens.server import create_server  # noqa: E402
from tests.helpers import free_tcp_port, wait_until  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class LiveServer:
    """在后台线程里运行一个真实 HomeLens HTTP 服务。"""

    def __init__(self, tmpdir: str, *, lan: bool = False):
        self.port = free_tcp_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.tmpdir = tmpdir
        self.srv = create_server(
            "127.0.0.1", self.port, tmpdir,
            start_mock=False, auto_start=True, poll_interval=1.0,
            start_powerlens=True, powerlens_lan=lan, powerlens_interval=0.2,
        )
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def close(self):
        try:
            self.srv.shutdown()
            self.thread.join(timeout=3.0)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.srv.server_close()
        except Exception:  # noqa: BLE001
            pass

    def call(self, method: str, path: str, body: dict | None = None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with OPENER.open(req, timeout=6.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:  # noqa: BLE001
                payload = {"error": f"HTTP {exc.code}"}
            return exc.code, payload


def make_phone_payload(node_id: str = "test-phone-1", screen_on: bool = True, ttl: int = 60) -> dict:
    now_ms = int(time.time() * 1000)
    return {
        "schema": "homelens.power.sync.v1",
        "node_id": node_id,
        "name": "Leo 的手机",
        "ip": "192.168.1.88",
        "http_port": 8765,
        "platform": "android",
        "platform_label": "Android",
        "version": "0.6.0",
        "sent_at": now_ms,
        "ttl_sec": ttl,
        "snapshot": {
            "ts": now_ms,
            "host": {"name": "Leo 的手机", "platform": "Android", "platform_id": "android", "version": "0.6.0"},
            "power": {
                "total_w": 4.6, "mode": "estimated", "source": "model", "today_wh": 12.3,
                "battery": {"percent": 64.0, "state": "Discharging", "charging": False,
                            "plugged": False, "screen_on": screen_on, "temp_c": 33.0},
            },
            "cpu": {"percent": 22.0, "temp_c": 38.0},
            "memory": {"percent": 44.0, "used_gb": 3.4, "total_gb": 8.0},
            "network": {"down_mbps": 0.4, "up_mbps": 0.1},
            "thermal": {"max_temp_c": 38.0},
        },
    }


class LanSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_recv = tempfile.TemporaryDirectory(prefix="homelens-sync-recv-")
        cls.tmp_send = tempfile.TemporaryDirectory(prefix="homelens-sync-send-")
        cls.recv = LiveServer(cls.tmp_recv.name)
        cls.send = LiveServer(cls.tmp_send.name)
        # 等双方采集器出第一帧快照
        wait_until(lambda: cls.recv.call("GET", "/api/powerlens/snapshot")[0] == 200, 5.0)
        wait_until(lambda: cls.send.call("GET", "/api/powerlens/snapshot")[0] == 200, 5.0)
        wait_until(lambda: (cls.send.call("GET", "/api/powerlens/info")[1] or {}).get("http_port", 0) > 0, 5.0)

    @classmethod
    def tearDownClass(cls):
        cls.send.close()
        cls.recv.close()
        cls.tmp_send.cleanup()
        cls.tmp_recv.cleanup()

    def test_01_info_and_sync_endpoint(self):
        status, info = self.recv.call("GET", "/api/powerlens/info")
        self.assertEqual(status, 200)
        self.assertTrue(info.get("sync_enabled"))
        self.assertEqual(info.get("sync_endpoint"), "/api/powerlens/sync/upload")
        self.assertEqual(info.get("home_app"), "HomeLens")
        status, sync = self.recv.call("GET", "/api/powerlens/sync")
        self.assertEqual(status, 200)
        self.assertTrue(sync["ok"])
        self.assertTrue(sync["available"])
        self.assertTrue(sync["receive"]["port"] > 0)
        # 测试服务只监听 127.0.0.1：应如实提示局域网不可达
        self.assertFalse(sync["receive"]["reachable"])
        self.assertIn("127.0.0.1", sync["receive"]["hint"])
        self.assertIn("sync/upload", sync["receive"]["local_url"])

    def test_02_discover_finds_receiver(self):
        status, data = self.send.call("POST", "/api/powerlens/sync/discover", {"cidr": "127.0.0.1/32", "port": self.recv.port})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["scanned"], 1)
        cands = data["candidates"]
        self.assertTrue(any(c["port"] == self.recv.port and c["sync_enabled"] for c in cands), data)
        cand = next(c for c in cands if c["port"] == self.recv.port)
        self.assertIn("HomeLens", str(cand.get("home_app")))
        self.assertEqual(cand["address"], f"127.0.0.1:{self.recv.port}")

    def test_03_add_target_push_and_aggregate(self):
        addr = f"127.0.0.1:{self.recv.port}"
        status, added = self.send.call("POST", "/api/powerlens/sync/targets", {"address": addr})
        self.assertEqual(status, 200, added)
        self.assertTrue(added["ok"])
        self.assertEqual(added["target"]["address"], addr)
        # 重复添加幂等
        status, again = self.send.call("POST", "/api/powerlens/sync/targets", {"address": addr})
        self.assertEqual(status, 200)
        self.assertTrue(again["ok"])
        self.assertTrue(again["existing"])

        # 目标持久化到 sync.json
        cfg_file = Path(self.tmp_send.name) / "powerlens" / "sync.json"
        self.assertTrue(cfg_file.exists())
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertTrue(any(t["host"] == "127.0.0.1" and int(t["port"]) == self.recv.port for t in cfg["targets"]))

        status, pushed = self.send.call("POST", "/api/powerlens/sync/push", {})
        self.assertEqual(status, 200, pushed)
        self.assertTrue(pushed["ok"], pushed)
        self.assertEqual(pushed["pushed"], 1)
        self.assertEqual(pushed["total"], 1)
        self.assertTrue(pushed["results"][0]["ok"])
        self.assertTrue(pushed["sync"]["last_push"]["ok"])
        self.assertGreaterEqual(pushed["sync"]["push_count"], 1)

        # 接收端 cluster：设备表出现 pushed 节点、总功耗为两台之和、sync.received_count=1
        status, cluster = self.recv.call("GET", "/api/powerlens/cluster")
        self.assertEqual(status, 200, cluster)
        devices = cluster["devices"]
        pushed_devs = [d for d in devices if d.get("pushed")]
        self.assertEqual(len(pushed_devs), 1)
        d = pushed_devs[0]
        self.assertTrue(d["online"])
        self.assertEqual(d["sync_mode"], "push")
        self.assertEqual(d["ip"], "127.0.0.1")
        self.assertIsNotNone(d["power_w"])
        self.assertAlmostEqual(d["power_w"], cluster["summary"]["power_total_w"] - sum(
            x["power_w"] for x in devices if x is not d and x.get("online")), places=3)
        sync = cluster["sync"]
        self.assertTrue(sync["available"])
        self.assertGreaterEqual(sync["received_count"], 1)
        self.assertGreaterEqual(sync["receive_total"], 1)
        self.assertEqual(len(sync["synced_devices"]), 1)
        self.assertTrue(sync["synced_devices"][0]["online"])
        # peers 里也有 pushed 标记
        self.assertTrue(any(p.get("pushed") for p in cluster["peers"]))
        # 接收数据落盘
        recv_file = Path(self.tmp_recv.name) / "powerlens" / "sync_received.json"
        self.assertTrue(recv_file.exists())
        saved = json.loads(recv_file.read_text(encoding="utf-8"))
        self.assertTrue(any(n["node_id"] == d["node_id"] for n in saved["nodes"]))

    def test_04_reject_bad_and_self_upload(self):
        # 协议不匹配
        bad = make_phone_payload("bad-1")
        bad["schema"] = "wrong.schema"
        status, res = self.recv.call("POST", "/api/powerlens/sync/upload", bad)
        self.assertEqual(status, 400)
        self.assertFalse(res["ok"])
        self.assertIn("schema", res["error"])
        # 缺少 snapshot
        bad2 = make_phone_payload("bad-2")
        bad2.pop("snapshot")
        status, res = self.recv.call("POST", "/api/powerlens/sync/upload", bad2)
        self.assertEqual(status, 400)
        self.assertFalse(res["ok"])
        # 不能向本机自己上传
        _, info = self.recv.call("GET", "/api/powerlens/info")
        self_payload = make_phone_payload(info["node_id"])
        status, res = self.recv.call("POST", "/api/powerlens/sync/upload", self_payload)
        self.assertEqual(status, 400)
        self.assertIn("自身", res["error"])
        # power.total_w 异常
        bad3 = make_phone_payload("bad-3")
        bad3["snapshot"]["power"]["total_w"] = -5
        status, res = self.recv.call("POST", "/api/powerlens/sync/upload", bad3)
        self.assertEqual(status, 400)

    def test_05_phone_upload_updates_phone_summary_and_fish(self):
        payload = make_phone_payload("test-phone-1", screen_on=True)
        status, res = self.recv.call("POST", "/api/powerlens/sync/upload", payload)
        self.assertEqual(status, 200, res)
        self.assertTrue(res["ok"])
        self.assertEqual(res["node_id"], "test-phone-1")
        self.assertAlmostEqual(res["power_w"], 4.6, places=2)

        status, cluster = self.recv.call("GET", "/api/powerlens/cluster")
        self.assertEqual(status, 200)
        phone = cluster["summary"]["phone"]
        self.assertGreaterEqual(phone["devices_online"], 1)
        self.assertGreaterEqual(phone["power_total_w"], 4.6)
        self.assertEqual(phone["screen_on_count"], 1)
        p = next(x for x in phone["phones"] if x["name"] == "Leo 的手机")
        self.assertTrue(p["online"])
        self.assertTrue(p["screen_on"])
        self.assertTrue(p["pushed"])
        self.assertAlmostEqual(p["battery_percent"], 64.0)
        self.assertAlmostEqual(p["today_wh"], 12.3)
        phone_dev = next(d for d in cluster["devices"] if d.get("pushed") and d.get("node_id") == "test-phone-1")
        self.assertEqual(phone_dev["kind"], "phone")
        self.assertTrue(phone_dev["online"])

        # 大肥鱼状态：检测到手机亮屏 → phone 状态
        status, fish = self.recv.call("GET", "/api/fish/state")
        self.assertEqual(status, 200, fish)
        self.assertEqual(fish["mode"], "phone", fish)
        self.assertTrue(fish["detected"]["phone"]["active"])
        self.assertTrue(any(x["name"] == "Leo 的手机" for x in fish["detected"]["phone"]["phones"]))

        # 同一 node_id 重复上传只保留一个设备，更新数据而不重复累加
        payload2 = make_phone_payload("test-phone-1", screen_on=False)
        payload2["snapshot"]["power"]["total_w"] = 1.1
        status, res2 = self.recv.call("POST", "/api/powerlens/sync/upload", payload2)
        self.assertEqual(status, 200)
        _, cluster2 = self.recv.call("GET", "/api/powerlens/cluster")
        pushed_phones = [d for d in cluster2["devices"] if d.get("pushed") and d.get("kind") == "phone"]
        self.assertEqual(len(pushed_phones), 1)
        self.assertAlmostEqual(pushed_phones[0]["power_w"], 1.1, places=2)
        self.assertFalse(pushed_phones[0]["screen_on"])

        # 清理手机上传节点，避免影响后续自动上传断言（直接通过上传一个过期 TTL 不可行，这里保留即可）
        status, removed = self.recv.call("DELETE", "/api/powerlens/sync/targets", {"address": "nonexistent:1"})
        self.assertEqual(status, 404)

    def test_06_auto_upload_loop(self):
        status, cfg = self.send.call("POST", "/api/powerlens/sync/config", {"auto": True, "interval": 1})
        self.assertEqual(status, 200, cfg)
        self.assertTrue(cfg["sync"]["auto"])
        self.assertAlmostEqual(cfg["sync"]["interval"], 1.0)
        # 记录接收端当前接收次数，等待自动上传使 push_count / receive_total 增长
        _, before = self.send.call("GET", "/api/powerlens/sync")
        before_push = before["push_count"]
        before_recv = self.recv.call("GET", "/api/powerlens/cluster")[1]["sync"]["receive_total"]
        ok = wait_until(
            lambda: (self.recv.call("GET", "/api/powerlens/cluster")[1]["sync"]["receive_total"] > before_recv
                     and self.send.call("GET", "/api/powerlens/sync")[1]["push_count"] > before_push),
            timeout=6.0,
        )
        self.assertTrue(ok, "自动上传线程未在 6 秒内产生新的上传")
        status, cfg = self.send.call("POST", "/api/powerlens/sync/config", {"auto": False})
        self.assertEqual(status, 200)
        self.assertFalse(cfg["sync"]["auto"])
        _, state = self.send.call("GET", "/api/powerlens/sync")
        self.assertTrue(state["last_push"]["ok"])
        self.assertGreaterEqual(state["push_count"], 2)

        # 非法配置参数
        status, res = self.send.call("POST", "/api/powerlens/sync/config", {"interval": "abc"})
        self.assertEqual(status, 400)
        self.assertFalse(res["ok"])

    def test_07_invalid_target_and_discover(self):
        status, res = self.send.call("POST", "/api/powerlens/sync/targets", {"address": "bad host!!"})
        self.assertEqual(status, 400)
        self.assertFalse(res["ok"])
        status, res = self.send.call("POST", "/api/powerlens/sync/targets", {"address": f"127.0.0.1:{self.send.port}"})
        self.assertEqual(status, 400)
        self.assertIn("自身", res["error"])
        status, res = self.send.call("POST", "/api/powerlens/sync/discover", {"cidr": "not-a-cidr"})
        self.assertEqual(status, 400)
        self.assertFalse(res["ok"])
        # 不存在的目标立即上传 → 部分/全部失败但不崩
        addr = "127.0.0.1:1"
        status, added = self.send.call("POST", "/api/powerlens/sync/targets", {"address": addr})
        self.assertEqual(status, 200)
        # 只针对不存在的地址上传，用 host/port 定向
        status, pushed = self.send.call("POST", "/api/powerlens/sync/push", {"host": "127.0.0.1", "port": 1})
        self.assertEqual(status, 200)
        self.assertFalse(pushed["ok"])
        self.assertEqual(pushed["pushed"], 0)
        self.assertTrue(pushed["error"])
        status, removed = self.send.call("DELETE", "/api/powerlens/sync/targets", {"address": addr})
        self.assertEqual(status, 200)
        self.assertTrue(removed["ok"])
        self.assertFalse(any(t["address"] == addr for t in removed["sync"]["targets"]))


if __name__ == "__main__":
    unittest.main()