"""核心层测试：物模型校验、HomeCore 轮询/控制/零平台模式/事件。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import wait_until  # noqa: E402
from homelens.core import EventBus, Store, CAPABILITY_SPECS, validate_value, CapabilityError  # noqa: E402
from homelens.core.manager import HomeCore, DeviceNotFound, PlatformNotFound, AdapterExecutionError  # noqa: E402


class ModelTests(unittest.TestCase):
    def test_validate_bool_and_numbers(self):
        self.assertIs(validate_value("on_off", True), True)
        self.assertIs(validate_value("on_off", False), False)
        with self.assertRaises(CapabilityError):
            validate_value("on_off", 0)
        with self.assertRaises(CapabilityError):
            validate_value("on_off", "yes")
        self.assertEqual(validate_value("brightness", 50), 50)
        self.assertEqual(validate_value("brightness", "80"), 80)
        with self.assertRaises(CapabilityError):
            validate_value("brightness", 101)
        with self.assertRaises(CapabilityError):
            validate_value("brightness", -1)
        self.assertEqual(validate_value("target_temp", 26.5), 26.5)
        with self.assertRaises(CapabilityError):
            validate_value("target_temp", 40)

    def test_validate_enum_and_readonly(self):
        self.assertEqual(validate_value("hvac_mode", "cool"), "cool")
        with self.assertRaises(CapabilityError):
            validate_value("hvac_mode", "turbo")
        with self.assertRaises(CapabilityError):
            validate_value("power_w", 10)  # 只读能力不可写
        self.assertFalse(CAPABILITY_SPECS["power_w"]["control"])
        self.assertTrue(CAPABILITY_SPECS["on_off"]["control"])


class CoreDemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homelens-core-")
        self.store = Store(self.tmp.name)
        self.bus = EventBus()
        self.core = HomeCore(self.store, self.bus, auto_start=True, poll_interval=0.15)
        ok = wait_until(lambda: next(p for p in self.core.list_platforms() if p["id"] == "demo")["status"] == "connected", timeout=5)
        self.assertTrue(ok, "demo 平台未在超时内连接")

    def tearDown(self):
        self.core.stop()
        self.tmp.cleanup()

    def test_demo_devices_and_power_summary(self):
        data = self.core.list_devices()
        self.assertEqual(data["summary"]["total"], 12)
        self.assertEqual(data["summary"]["online"], 12)
        self.assertEqual(data["summary"]["platforms_enabled"], ["demo"])
        self.assertEqual(data["summary"]["power_w_total"], 2021.0)
        self.assertEqual(data["summary"]["power_sources"], 9)
        names = {d["id"]: d["name"] for d in data["devices"]}
        self.assertEqual(names["demo:living_light"], "客厅主灯")
        light = next(d for d in data["devices"] if d["id"] == "demo:living_light")
        self.assertTrue(light["online"])
        self.assertIn("category_label", light)
        self.assertEqual(light["state"]["power_w"], 24.0)
        # 对外只暴露 capabilities 内的状态
        ac = next(d for d in data["devices"] if d["id"] == "demo:living_ac")
        self.assertEqual(ac["state"]["power_w"], 1080.0)
        self.assertEqual(ac["category"], "climate")

    def test_control_updates_state_and_power(self):
        q = self.bus.subscribe()
        out = self.core.execute("demo:living_light", "on_off", False)
        self.assertFalse(out["state"]["on_off"])
        self.assertEqual(out["state"]["power_w"], 0.0)
        data = self.core.list_devices()
        self.assertEqual(data["summary"]["power_w_total"], 1997.0)
        types = []
        while not q.empty():
            types.append(q.get_nowait()["type"])
        self.assertIn("devices_changed", types)
        self.bus.unsubscribe(q)
        # 再打开并调亮度
        self.core.execute("demo:living_light", "on_off", True)
        self.core.execute("demo:living_light", "brightness", 100)
        data = self.core.list_devices()
        light = next(d for d in data["devices"] if d["id"] == "demo:living_light")
        self.assertEqual(light["state"]["brightness"], 100)
        self.assertEqual(light["state"]["power_w"], 24.0)

    def test_control_errors(self):
        with self.assertRaises(CapabilityError):
            self.core.execute("demo:living_light", "brightness", 500)
        with self.assertRaises(CapabilityError):
            self.core.execute("demo:living_light", "power_w", 1)
        with self.assertRaises(CapabilityError):
            self.core.execute("demo:living_light", "nonexistent_cap", 1)
        with self.assertRaises(CapabilityError):
            # 电视没有 brightness
            self.core.execute("demo:living_tv", "brightness", 10)
        with self.assertRaises(DeviceNotFound):
            self.core.execute("demo:no_such_device", "on_off", True)
        with self.assertRaises(PlatformNotFound):
            self.core.set_platform("no_such_platform", enabled=True)
        with self.assertRaises(PlatformNotFound):
            self.core.test_platform("no_such_platform")

    def test_zero_platform_mode_and_reenable(self):
        p = self.core.set_platform("demo", enabled=False)
        self.assertFalse(p["enabled"])
        self.assertEqual(p["status"], "disabled")
        data = self.core.list_devices()
        self.assertEqual(data["summary"]["total"], 0)
        self.assertEqual(data["summary"]["power_w_total"], 0.0)
        self.assertEqual(data["summary"]["platforms_enabled"], [])
        # 重新启用后恢复
        self.core.set_platform("demo", enabled=True)
        ok = wait_until(lambda: self.core.list_devices()["summary"]["total"] == 12, timeout=5)
        self.assertTrue(ok)

    def test_secret_masking_and_keep_on_empty(self):
        p = self.core.set_platform("ha", enabled=False, config={"base_url": "http://127.0.0.1:1", "token": "super-secret"})
        self.assertEqual(p["config"]["token"], "")
        self.assertIn("token", p["secrets_set"])
        self.assertEqual(p["config"]["base_url"], "http://127.0.0.1:1")
        # 落盘保留真实值
        saved = self.store.load_config()["platforms"]["ha"]["config"]
        self.assertEqual(saved["token"], "super-secret")
        # 留空提交不覆盖旧密钥
        self.core.set_platform("ha", config={"base_url": "http://127.0.0.1:2", "token": ""})
        saved = self.store.load_config()["platforms"]["ha"]["config"]
        self.assertEqual(saved["token"], "super-secret")
        self.assertEqual(saved["base_url"], "http://127.0.0.1:2")
        # 掩码也保持旧值
        self.core.set_platform("ha", config={"token": "••••••••"})
        self.assertEqual(self.store.load_config()["platforms"]["ha"]["config"]["token"], "super-secret")
        # 新密钥生效
        self.core.set_platform("ha", config={"token": "new-secret"})
        self.assertEqual(self.store.load_config()["platforms"]["ha"]["config"]["token"], "new-secret")

    def test_test_platform_demo_and_haier_unconfigured(self):
        r = self.core.test_platform("demo")
        self.assertTrue(r["ok"])
        self.assertIn("12", r["message"])
        r2 = self.core.test_platform("haier")
        self.assertFalse(r2["ok"])
        self.assertIn("client_id", r2["message"])

    def test_persistence_across_restart(self):
        self.core.execute("demo:living_light", "on_off", False)
        self.core.stop()
        core2 = HomeCore(self.store, self.bus, auto_start=False)
        try:
            # 新核心加载的 demo 平台配置启用；状态重新从初始值开始（仿真平台不持久化设备状态）
            plats = core2.list_platforms()
            demo = next(p for p in plats if p["id"] == "demo")
            self.assertTrue(demo["enabled"])
            self.assertIn("ha", [p["id"] for p in plats])
        finally:
            core2.stop()

    def test_disable_platform_marks_devices_gone_and_execute_fails(self):
        self.core.set_platform("demo", enabled=False)
        with self.assertRaises((DeviceNotFound, AdapterExecutionError)):
            self.core.execute("demo:living_light", "on_off", True)


if __name__ == "__main__":
    unittest.main()