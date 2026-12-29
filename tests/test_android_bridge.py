"""Android APK 启动桥（homelens.android_bridge）测试：模拟 Chaquopy 调用 start(dataDir) 后的进程内服务。"""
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

from homelens import __version__, android_bridge  # noqa: E402


class AndroidBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homelens-android-")
        self._old_env = os.environ.get("HOMELENS_POWERLENS_LAN")
        os.environ["HOMELENS_POWERLENS_LAN"] = "0"
        android_bridge.stop()

    def tearDown(self):
        android_bridge.stop()
        if self._old_env is None:
            os.environ.pop("HOMELENS_POWERLENS_LAN", None)
        else:
            os.environ["HOMELENS_POWERLENS_LAN"] = self._old_env
        self.tmp.cleanup()

    def test_start_serves_full_ui_and_embedded_powerlens(self):
        port = android_bridge.start(self.tmp.name)
        self.assertGreater(port, 0)
        self.assertTrue(android_bridge.running())
        # 重复调用返回同一端口（Activity 重建 / 二次启动不会重复占用资源）
        self.assertEqual(android_bridge.start(self.tmp.name), port)
        base = f"http://127.0.0.1:{port}"

        health = json.load(urllib.request.urlopen(base + "/api/health", timeout=5))
        self.assertEqual(health["app"], "HomeLens")
        self.assertEqual(health["version"], __version__)
        self.assertTrue(health["powerlens_embedded"])
        self.assertTrue(health["powerlens_available"])

        # APK 首次启动自动导入随包附带的示例三居室户型（5 空间 / 23 物品）
        house_payload = json.load(urllib.request.urlopen(base + "/api/house", timeout=5))
        house = house_payload.get("house") or {}
        self.assertIn("示例三居室", house.get("name", ""))
        self.assertEqual(house.get("stats", {}).get("rooms"), 5)
        self.assertEqual(house.get("stats", {}).get("items"), 23)
        first_house_id = house.get("id")

        with urllib.request.urlopen(base + "/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn("HomeLens", html)
        self.assertIn("page-power", html)
        for path in ("/static/power.js", "/static/power.css", "/static/vendor/three/three.module.js"):
            with urllib.request.urlopen(base + path, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 1000)

        info = json.load(urllib.request.urlopen(base + "/api/powerlens/info", timeout=5))
        self.assertTrue(info["embedded"])
        self.assertEqual(info["home_app"], "HomeLens")
        snap = json.load(urllib.request.urlopen(base + "/api/powerlens/snapshot", timeout=8))
        self.assertGreater(snap["power"]["total_w"], 0)

        android_bridge.stop()
        self.assertFalse(android_bridge.running())

        # 同一数据目录再次启动不会重复导入或覆盖已导入的户型
        port2 = android_bridge.start(self.tmp.name)
        self.assertGreater(port2, 0)
        base2 = f"http://127.0.0.1:{port2}"
        house2 = (json.load(urllib.request.urlopen(base2 + "/api/house", timeout=5)).get("house") or {})
        self.assertEqual(house2.get("id"), first_house_id)
        cfg2 = json.loads((Path(self.tmp.name) / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg2.get("bundled_house", {}).get("tag"), "sample-v1")

        android_bridge.stop()

    def test_mainactivity_hides_splash_container_on_page_finished(self):
        """回归：v0.5.5 只隐藏 statusView 没隐藏整个 splash 容器，导致 ProgressBar 一直转圈盖住已加载的页面。"""
        src = (ROOT / "android/app/src/main/java/com/homelens/app/MainActivity.java").read_text(encoding="utf-8")
        idx = src.index("public void onPageFinished")
        seg = src[idx:idx + 900]
        self.assertIn("getTag()", seg)
        self.assertIn("setVisibility(View.GONE)", seg)
        self.assertIn("progressBar", seg)

    def test_mobile_ui_buttons_visible_and_stable(self):
        """回归：手机端 6 个导航页签全部可见；3D 定位按钮在静态卡片头部，触摸期间定时重绘暂停。"""
        html = (ROOT / "homelens/web/index.html").read_text(encoding="utf-8")
        css = (ROOT / "homelens/web/static/style.css").read_text(encoding="utf-8")
        js = (ROOT / "homelens/web/static/app.js").read_text(encoding="utf-8")
        self.assertIn('id="dash-pc-locate"', html)
        self.assertIn("grid-template-columns: repeat(3, minmax(0, 1fr))", css)
        self.assertIn("touchBusy", js)
        self.assertNotIn("data-locate-pc=\"${esc(locateKey)}\"", js)

    def test_deferred_powerlens_enables_in_background(self):
        """Android 启动桥的延迟 PowerLens 模式：端口先返回、功耗模块随后台线程启用，阶段文件可读。"""
        port = android_bridge.start(self.tmp.name, defer_powerlens=True)
        base = f"http://127.0.0.1:{port}"
        health = json.load(urllib.request.urlopen(base + "/api/health", timeout=5))
        self.assertEqual(health["app"], "HomeLens")
        # PowerLens 在后台线程启用，轮询等待就绪
        info = {}
        deadline = time.time() + 10
        while time.time() < deadline:
            info = json.load(urllib.request.urlopen(base + "/api/powerlens/info", timeout=5))
            if info.get("available") is True:
                break
            time.sleep(0.1)
        self.assertTrue(info.get("available"), info)
        self.assertEqual(info.get("home_app"), "HomeLens")
        stage = (Path(self.tmp.name) / "boot_stage.txt").read_text(encoding="utf-8")
        self.assertIn("服务已就绪", stage)


if __name__ == "__main__":
    unittest.main()
