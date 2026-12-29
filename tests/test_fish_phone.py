"""手机功耗总耗电 + DeepSeek 大肥鱼状态机测试。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from homelens import fish as fish_mod  # noqa: E402
from homelens.core.store import Store  # noqa: E402
from homelens.fish import FishStateService, detect_steam_processes  # noqa: E402
from homelens.powerlens import platforms as pf  # noqa: E402
from homelens.powerlens.lan import LanManager, device_kind  # noqa: E402
from homelens.powerlens.power import battery as battery_mod  # noqa: E402
from homelens.server import create_server  # noqa: E402


class FakeCore:
    def __init__(self, devices):
        self.devices = devices

    def list_devices(self):
        return {"devices": self.devices, "summary": {}}


class FakePower:
    def __init__(self, devices):
        self.devices = devices

    def cluster(self):
        return {"devices": self.devices, "summary": {}}


def vacuum_device(on=True, mode="docked"):
    return {"id": "demo:robot", "name": "扫地机器人", "category": "vacuum", "online": True,
            "state": {"on_off": on, "mode": mode}}


def phone_node(screen_on=True, charging=False, percent=76.0):
    return {"key": "phone-1", "name": "Leo 的手机", "platform": "android", "platform_label": "Android",
            "kind": "phone", "online": True, "power_w": 4.2, "today_wh": 18.6,
            "battery_percent": percent, "battery_charging": charging, "screen_on": screen_on, "demo": False}


class FishStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homelens-fish-")
        self.store = Store(self.tmp.name)
        self.now = 1_780_000_000.0  # 2026-05 某日，仅作为固定时间戳，具体时刻由 helper 覆盖
        self.set_time(2026, 12, 28, 14, 0)
        self.devices = [vacuum_device(False)]
        self.phones = []
        self.steam = {"available": True, "active": False, "processes": []}

    def tearDown(self):
        self.tmp.cleanup()

    def set_time(self, y, mo, d, h, mi):
        import datetime as dt
        self.now = dt.datetime(y, mo, d, h, mi, 0).timestamp()

    def make(self, bedtime=("23:00", "06:00")):
        return FishStateService(
            FakeCore(self.devices), FakePower(self.phones), self.store,
            now_fn=lambda: self.now, steam_detector=lambda: self.steam, bedtime=bedtime,
        )

    def test_idle_daytime(self):
        st = self.make().state()
        self.assertEqual(st["mode"], "idle")
        self.assertEqual(st["scenario"], "auto")
        self.assertFalse(st["prompt"])

    def test_robot_cleaning_triggers_sweeping(self):
        self.devices = [vacuum_device(True, "cleaning")]
        st = self.make().state()
        self.assertEqual(st["mode"], "sweeping")
        self.assertIn("扫地机器人", st["source"])
        self.assertTrue(st["detected"]["sweeping"]["active"])

    def test_phone_screen_on_triggers_phone(self):
        self.phones = [phone_node(screen_on=True)]
        st = self.make().state()
        self.assertEqual(st["mode"], "phone")
        self.assertIn("Leo 的手机", st["summary"])
        self.assertTrue(st["detected"]["phone"]["active"])

    def test_steam_beats_phone_and_reports_process(self):
        self.phones = [phone_node(screen_on=True)]
        self.steam = {"available": True, "active": True, "processes": ["steamwebhelper", "cs2.exe"]}
        st = self.make().state()
        self.assertEqual(st["mode"], "steam")
        self.assertIn("Steam", st["title"])
        self.assertIn("steamwebhelper", st["source"])

    def test_night_sleep_tip_and_phone_night_note(self):
        self.set_time(2026, 12, 28, 23, 40)
        st = self.make().state()
        self.assertEqual(st["mode"], "sleep_tip")
        self.assertTrue(st["prompt"])
        self.assertIn("夜深人静", st["title"])
        self.phones = [phone_node(screen_on=True)]
        st2 = self.make().state()
        self.assertEqual(st2["mode"], "phone")
        self.assertIn("夜深了", st2["night_note"])

    def test_watch_sleep_signal_priority_and_expiry(self):
        self.phones = [phone_node(screen_on=True)]
        svc = self.make()
        st = svc.set_watch_signal({"sleeping": True, "source": "harmony_watch"})
        self.assertEqual(st["mode"], "watch_sleep")
        self.assertIn("鸿蒙手表", st["summary"])
        self.assertTrue(st["prompt"])
        # 14 小时后过期，回到自动检测（此例手机亮屏 → phone；放到白天）
        self.set_time(2026, 12, 28, 14, 0)
        self.now += 15 * 3600
        st2 = svc.state()
        self.assertEqual(st2["mode"], "phone")
        st3 = svc.set_watch_signal({"sleeping": False})
        self.assertFalse(st3["detected"]["watch_sleep"]["active"])

    def test_scenario_override_persists_and_validates(self):
        svc = self.make()
        st = svc.set_scenario("watch_sleep")
        self.assertEqual(st["mode"], "watch_sleep")
        self.assertEqual(st["scenario"], "watch_sleep")
        self.assertIn("手动场景", st["source"])
        svc2 = self.make()
        self.assertEqual(svc2.state()["mode"], "watch_sleep")
        with self.assertRaises(ValueError):
            svc2.set_scenario("dance")

    def test_steam_detector_runs_and_returns_shape(self):
        res = detect_steam_processes()
        self.assertIsInstance(res, dict)
        self.assertIn("active", res)
        self.assertIn("processes", res)


class PhoneSummaryTests(unittest.TestCase):
    def test_device_kind(self):
        self.assertEqual(device_kind("android"), "phone")
        self.assertEqual(device_kind("harmonyos"), "phone")
        self.assertEqual(device_kind("ios"), "phone")
        self.assertEqual(device_kind("linux"), "computer")

    def test_extract_battery_and_screen(self):
        snap = {
            "power": {"total_w": 4.4, "mode": "estimated", "today_wh": 12.5, "source": "model", "runtime_min": 360,
                      "battery": {"percent": 81.0, "state": "Discharging", "plugged": False, "charging": False,
                                  "screen_on": True, "temp_c": 34.0}},
            "cpu": {"percent": 20}, "memory": {"percent": 40, "used_gb": 3, "total_gb": 8},
            "network": {"down_mbps": 0.2, "up_mbps": 0.1}, "ts": 123,
        }
        ex = LanManager._extract(snap)
        self.assertEqual(ex["battery_percent"], 81.0)
        self.assertEqual(ex["battery_state"], "Discharging")
        self.assertFalse(ex["battery_charging"])
        self.assertTrue(ex["screen_on"])
        self.assertEqual(ex["battery_runtime_min"], 360)

    def test_summarize_phone_totals(self):
        devices = [
            {"online": True, "kind": "computer", "power_w": 55.0, "today_wh": 300.0},
            {"online": True, "kind": "phone", "name": "手机 A", "key": "a", "power_w": 4.0, "today_wh": 20.0,
             "battery_percent": 80.0, "battery_charging": False, "battery_state": "Discharging", "screen_on": True},
            {"online": True, "kind": "phone", "name": "手机 B", "key": "b", "power_w": 6.0, "today_wh": 10.0,
             "battery_percent": 60.0, "battery_charging": True, "battery_state": "Charging", "screen_on": False},
            {"online": False, "kind": "phone", "name": "离线手机", "key": "c", "power_w": 99.0, "today_wh": 99.0},
        ]
        s = LanManager._summarize(devices)
        phone = s["phone"]
        self.assertEqual(phone["devices_online"], 2)
        self.assertAlmostEqual(phone["power_total_w"], 10.0)
        self.assertAlmostEqual(phone["today_wh"], 30.0)
        self.assertAlmostEqual(phone["battery_percent"], 70.0)
        self.assertEqual(phone["charging_count"], 1)
        self.assertEqual(phone["screen_on_count"], 1)
        self.assertEqual(len(phone["phones"]), 2)
        # 全局统计仍包含手机节点
        self.assertAlmostEqual(s["power_total_w"], 65.0)
        self.assertAlmostEqual(s["today_wh"], 330.0)

    def test_demo_phone_shape(self):
        d = LanManager._demo_phone(time.time())
        self.assertEqual(d["kind"], "phone")
        self.assertTrue(d["demo"])
        self.assertTrue(d["screen_on"])
        self.assertAlmostEqual(d["power_w"], 4.2)


class AndroidEnvTests(unittest.TestCase):
    def test_battery_reader_merges_android_env(self):
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / "android_env.json"
            env_file.write_text(json.dumps({
                "updated_at": time.time(), "battery_percent": 82.5, "charging": False,
                "screen_on": True, "temp_c": 34.2, "status": 3,
            }), encoding="utf-8")
            old_env = os.environ.get("HOMELENS_ANDROID_ENV")
            old_ps = os.environ.get("POWERLENS_SYS_POWER_SUPPLY")
            old_plat = pf.current
            try:
                os.environ["HOMELENS_ANDROID_ENV"] = str(env_file)
                os.environ["POWERLENS_SYS_POWER_SUPPLY"] = str(Path(td) / "none")
                pf.current = lambda: pf.ANDROID
                battery_mod._state.update(last=None, last_t=0.0)
                reader = battery_mod.BatteryReader()
                self.assertTrue(reader.ok)
                data = reader.read()
                self.assertIsNotNone(data)
                self.assertEqual(data["percent"], 82.5)
                self.assertEqual(data["state"], "Discharging")
                self.assertFalse(data["plugged"])
                self.assertTrue(data["screen_on"])
                self.assertEqual(data["temp_c"], 34.2)
                # 过期文件不再生效
                env_file.write_text(json.dumps({
                    "updated_at": time.time() - 9999, "battery_percent": 50.0, "charging": False,
                    "screen_on": False, "temp_c": 30.0,
                }), encoding="utf-8")
                battery_mod._state.update(last=None, last_t=0.0)
                self.assertIsNone(battery_mod.read_android_env())
            finally:
                battery_mod._state.update(last=None, last_t=0.0)
                pf.current = old_plat
                if old_env is None:
                    os.environ.pop("HOMELENS_ANDROID_ENV", None)
                else:
                    os.environ["HOMELENS_ANDROID_ENV"] = old_env
                if old_ps is None:
                    os.environ.pop("POWERLENS_SYS_POWER_SUPPLY", None)
                else:
                    os.environ["POWERLENS_SYS_POWER_SUPPLY"] = old_ps


class FishHttpApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="homelens-fish-http-")
        os.environ["HOMELENS_POWERLENS_LAN"] = "0"
        cls.srv = create_server("127.0.0.1", 0, cls.tmp.name, start_mock=False, start_powerlens=False, auto_start=False)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        import threading
        cls.thread = threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if body is not None else {})
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())

    def test_state_scenario_signal_api(self):
        status, st = self.call("GET", "/api/fish/state")
        self.assertEqual(status, 200)
        self.assertIn("mode", st)
        self.assertEqual(len(st["scenarios"]), 6)
        status, st2 = self.call("POST", "/api/fish/scenario", {"scenario": "sweeping"})
        self.assertEqual(st2["mode"], "sweeping")
        self.assertEqual(st2["scenario"], "sweeping")
        status, st3 = self.call("POST", "/api/fish/scenario", {"scenario": "auto"})
        self.assertEqual(st3["scenario"], "auto")
        # 无效场景返回 400
        req = urllib.request.Request(self.base + "/api/fish/scenario", data=json.dumps({"scenario": "nope"}).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("should reject invalid scenario")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
        # 手表睡眠信号
        status, st4 = self.call("POST", "/api/fish/signal", {"sleeping": True, "source": "harmony_watch"})
        self.assertEqual(st4["scenario"], "auto")
        self.assertEqual(st4["mode"], "watch_sleep")
        self.assertTrue(st4["detected"]["watch_sleep"]["active"])
        status, st5 = self.call("POST", "/api/fish/signal", {"sleeping": False})
        self.assertFalse(st5["detected"]["watch_sleep"]["active"])


if __name__ == "__main__":
    unittest.main()
