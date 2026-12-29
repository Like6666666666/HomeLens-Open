"""适配器测试：Home Assistant / 海尔 OAuth / PowerLens（均使用本地假服务，不访问外网）。"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import FakeHTTP, free_udp_port, wait_until  # noqa: E402
from homelens.adapters.base import AdapterContext  # noqa: E402
from homelens.adapters.ha import HomeAssistantAdapter  # noqa: E402
from homelens.adapters.haier import HaierAdapter  # noqa: E402
from homelens.adapters.powerlens import PowerLensAdapter, discover_nodes, parse_hosts  # noqa: E402
from homelens.core import EventBus, Store  # noqa: E402
from homelens.core.manager import HomeCore  # noqa: E402


def _ha_entities():
    return [
        {"entity_id": "light.living_light", "state": "on", "attributes": {"friendly_name": "客厅主灯", "brightness": 128, "area_name": "客厅"}},
        {"entity_id": "light.dimmed", "state": "off", "attributes": {"friendly_name": "卧室灯"}},
        {"entity_id": "climate.ac", "state": "heat_cool", "attributes": {"friendly_name": "客厅空调", "temperature": 26, "current_temperature": 27.5, "hvac_modes": ["off", "heat_cool", "cool"]}},
        {"entity_id": "sensor.temp", "state": "25.2", "attributes": {"friendly_name": "温度", "unit_of_measurement": "°C", "device_class": "temperature"}},
        {"entity_id": "sensor.hum", "state": "48", "attributes": {"friendly_name": "湿度", "unit_of_measurement": "%", "device_class": "humidity"}},
        {"entity_id": "sensor.power", "state": "600", "attributes": {"friendly_name": "总功率", "unit_of_measurement": "W", "device_class": "power"}},
        {"entity_id": "sensor.energy", "state": "1500", "attributes": {"friendly_name": "用电", "unit_of_measurement": "Wh", "device_class": "energy"}},
        {"entity_id": "cover.curtain", "state": "open", "attributes": {"friendly_name": "客厅窗帘", "current_position": 60}},
        {"entity_id": "lock.front", "state": "locked", "attributes": {"friendly_name": "入户锁"}},
        {"entity_id": "fan.purifier", "state": "on", "attributes": {"friendly_name": "净化器", "percentage": 70}},
        {"entity_id": "media_player.tv", "state": "on", "attributes": {"friendly_name": "电视", "volume_level": 0.3}},
        {"entity_id": "vacuum.bot", "state": "cleaning", "attributes": {"friendly_name": "扫地机"}},
        {"entity_id": "switch.plug", "state": "off", "attributes": {"friendly_name": "插座"}},
        {"entity_id": "sensor.illuminance", "state": "120", "attributes": {"friendly_name": "光照", "unit_of_measurement": "lx"}},
        {"entity_id": "binary_sensor.door", "state": "off", "attributes": {"friendly_name": "门磁"}},
        {"entity_id": "light.excluded", "state": "on", "attributes": {"friendly_name": "排除的灯"}},
        {"entity_id": "sensor.unavailable", "state": "unavailable", "attributes": {"friendly_name": "离线传感器", "unit_of_measurement": "°C", "device_class": "temperature"}},
    ]


class HAServer:
    def __init__(self, entities=None, token="test-token"):
        self.entities = entities if entities is not None else _ha_entities()
        self.token = token
        self.unauthorized = False

        def respond(method, path, headers, body):
            url = urlparse(path)
            if self.unauthorized or headers.get("authorization") != f"Bearer {self.token}":
                return 401, {"message": "Unauthorized"}, "application/json"
            if method == "GET" and url.path == "/api/":
                return 200, "API running.", "text/plain"
            if method == "GET" and url.path == "/api/states":
                return 200, self.entities, "application/json"
            if method == "POST" and url.path.startswith("/api/services/"):
                return 200, [], "application/json"
            return 404, {"message": "not found"}, "application/json"

        self.fake = FakeHTTP(respond)

    @property
    def base_url(self):
        return self.fake.base

    def service_calls(self):
        out = []
        for r in self.fake.json_requests("POST", "/api/services/"):
            parts = r["path"].split("/")
            out.append((parts[3], parts[4], r.get("json")))
        return out

    def close(self):
        self.fake.close()


class HomeAssistantAdapterTests(unittest.TestCase):
    def setUp(self):
        self.srv = HAServer()
        self.adapter = HomeAssistantAdapter({"base_url": self.srv.base_url, "token": "test-token", "exclude_entities": "light.excluded"}, AdapterContext(tempfile.mkdtemp(prefix="ha-")))

    def tearDown(self):
        self.srv.close()

    def test_connection(self):
        ok, msg = self.adapter.test()
        self.assertTrue(ok, msg)
        self.assertIn("17", msg)

    def test_mapping_all_domains(self):
        devices = {d.native_id: d for d in self.adapter.poll()}
        self.assertEqual(len(devices), 14)  # 排除 excluded、光照、binary_sensor 共 3 个
        self.assertNotIn("light.excluded", devices)
        self.assertNotIn("sensor.illuminance", devices)
        self.assertNotIn("binary_sensor.door", devices)

        light = devices["light.living_light"]
        self.assertEqual(light.id, "ha:light.living_light")
        self.assertEqual(light.category, "light")
        self.assertEqual(light.room, "客厅")
        self.assertEqual(light.state["on_off"], True)
        self.assertEqual(light.state["brightness"], 50)

        ac = devices["climate.ac"]
        self.assertEqual(ac.category, "climate")
        self.assertEqual(ac.state["hvac_mode"], "auto")  # heat_cool -> auto
        self.assertEqual(ac.state["target_temp"], 26.0)
        self.assertEqual(ac.state["temperature"], 27.5)
        self.assertEqual(ac.vendor_extras["mapped_hvac_modes"], ["off", "auto", "cool"])

        self.assertEqual(devices["sensor.temp"].state["temperature"], 25.2)
        self.assertEqual(devices["sensor.hum"].state["humidity"], 48.0)
        self.assertEqual(devices["sensor.power"].state["power_w"], 600.0)
        self.assertEqual(devices["sensor.energy"].state["energy_kwh"], 1.5)
        self.assertEqual(devices["cover.curtain"].state["position"], 60)
        self.assertEqual(devices["cover.curtain"].category, "curtain")
        self.assertEqual(devices["lock.front"].state["lock"], True)
        self.assertEqual(devices["fan.purifier"].state["fan_speed"], "high")
        self.assertEqual(devices["media_player.tv"].state["volume"], 30)
        self.assertEqual(devices["vacuum.bot"].state["mode"], "cleaning")
        self.assertEqual(devices["switch.plug"].state["on_off"], False)
        self.assertFalse(devices["sensor.unavailable"].online)

    def test_execute_services(self):
        devices = {d.native_id: d for d in self.adapter.poll()}
        patch = self.adapter.execute(devices["light.living_light"], "brightness", 30)
        self.assertEqual(patch["on_off"], True)
        self.adapter.execute(devices["climate.ac"], "hvac_mode", "auto")
        self.adapter.execute(devices["climate.ac"], "target_temp", 24.5)
        self.adapter.execute(devices["cover.curtain"], "position", 25)
        self.adapter.execute(devices["lock.front"], "lock", False)
        self.adapter.execute(devices["fan.purifier"], "fan_speed", "low")
        self.adapter.execute(devices["media_player.tv"], "volume", 40)
        patch2 = self.adapter.execute(devices["vacuum.bot"], "on_off", False)
        self.assertEqual(patch2["mode"], "docked")
        self.adapter.execute(devices["switch.plug"], "on_off", True)
        calls = self.srv.service_calls()
        self.assertIn(("light", "turn_on", {"entity_id": "light.living_light", "brightness": 76}), calls)
        self.assertIn(("climate", "set_hvac_mode", {"entity_id": "climate.ac", "hvac_mode": "heat_cool"}), calls)
        self.assertIn(("climate", "set_temperature", {"entity_id": "climate.ac", "temperature": 24.5}), calls)
        self.assertIn(("cover", "set_cover_position", {"entity_id": "cover.curtain", "position": 25}), calls)
        self.assertIn(("lock", "unlock", {"entity_id": "lock.front"}), calls)
        self.assertIn(("fan", "set_percentage", {"entity_id": "fan.purifier", "percentage": 33}), calls)
        self.assertIn(("media_player", "volume_set", {"entity_id": "media_player.tv", "volume_level": 0.4}), calls)
        self.assertIn(("vacuum", "return_to_base", {"entity_id": "vacuum.bot"}), calls)
        self.assertIn(("switch", "turn_on", {"entity_id": "switch.plug"}), calls)
        with self.assertRaises(ValueError):
            self.adapter.execute(devices["lock.front"], "on_off", True)

    def test_token_invalid_and_config_errors(self):
        self.srv.unauthorized = True
        ok, msg = self.adapter.test()
        self.assertFalse(ok)
        self.assertIn("401", msg)
        bad = HomeAssistantAdapter({"base_url": "ftp://x", "token": "t"})
        self.assertFalse(bad.test()[0])
        with self.assertRaises(ValueError):
            HomeAssistantAdapter({"base_url": "http://x", "token": ""}).poll()

    def test_ha_plus_demo_duplicate_and_power(self):
        tmp = tempfile.TemporaryDirectory(prefix="homelens-ha-core-")
        store = Store(tmp.name)
        core = HomeCore(store, EventBus(), auto_start=True, poll_interval=0.15)
        try:
            self.assertTrue(wait_until(lambda: next(p for p in core.list_platforms() if p["id"] == "demo")["status"] == "connected", timeout=5))
            core.set_platform("ha", enabled=True, config={"base_url": self.srv.base_url, "token": "test-token", "exclude_entities": "light.excluded"})
            ok = wait_until(lambda: next(p for p in core.list_platforms() if p["id"] == "ha")["status"] == "connected", timeout=5)
            self.assertTrue(ok)
            data = core.list_devices()
            self.assertEqual(data["summary"]["total"], 26)  # 12 demo + 14 ha
            self.assertEqual(data["summary"]["power_w_total"], 2021.0 + 600.0)
            self.assertEqual(data["summary"]["online"], 25)  # HA 的 unavailable 传感器算离线
            self.assertTrue(any(set(g) == {"demo:living_light", "ha:light.living_light"} for g in data["duplicates"]), data["duplicates"])
            dev = core.execute("ha:light.living_light", "on_off", False)
            self.assertFalse(dev["state"]["on_off"])
            self.assertIn(("light", "turn_off", {"entity_id": "light.living_light"}), self.srv.service_calls())
            # 停用 HA 后只剩 demo
            core.set_platform("ha", enabled=False)
            data = core.list_devices()
            self.assertEqual(data["summary"]["total"], 12)
            self.assertEqual(data["summary"]["power_w_total"], 2021.0)
        finally:
            core.stop()
            tmp.cleanup()


class HaierAdapterTests(unittest.TestCase):
    def setUp(self):
        self.token_calls = []
        self.state = {"token_mode": "ok", "require_token": "tok-1"}

        def respond(method, path, headers, body):
            if method == "POST" and path == "/oauth/token":
                form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                self.token_calls.append(form)
                if form.get("grant_type") == "authorization_code" and form.get("code") == "good-code":
                    return 200, {"access_token": "tok-1", "refresh_token": "ref-1", "expires_in": 3600, "scope": "openid"}, "application/json"
                if form.get("grant_type") == "refresh_token" and form.get("refresh_token") == "ref-1":
                    return 200, {"access_token": "tok-2", "refresh_token": "ref-2", "expires_in": 3600}, "application/json"
                return 400, {"error": "invalid_grant"}, "application/json"
            if headers.get("authorization") != f"Bearer {self.state['require_token']}":
                return 401, {"error": "invalid_token"}, "application/json"
            if method == "GET" and path == "/devices":
                return 200, {"data": {"devices": [
                    {"id": "A1", "name": "海尔客厅空调", "category": "ac", "room": "客厅", "online": True,
                     "status": {"on": "true", "temp": 26, "current_temp": 28.5, "mode": "cool", "fan_speed": "high", "power_w": 900}},
                    {"id": "L1", "name": "海尔吸顶灯", "category": "light", "room": "主卧",
                     "properties": {"on_off": "1", "brightness": 60}},
                    {"id": "X1", "name": "未知设备", "category": "mystery"},
                    {"name": "没有 id 的设备"},
                ]}}, "application/json"
            if method == "POST" and path == "/devices/A1/commands":
                return 200, {"ok": True}, "application/json"
            return 404, {"error": "not found"}, "application/json"

        self.fake = FakeHTTP(respond)
        self.saved = []
        self.ctx = AdapterContext(tempfile.mkdtemp(prefix="haier-"), persist=lambda pid, updates: self.saved.append((pid, dict(updates))))
        self.cfg = {
            "client_id": "cid", "client_secret": "csecret",
            "auth_url": "https://account.haier.com/oauth/authorize", "token_url": self.fake.base + "/oauth/token",
            "api_base": self.fake.base, "redirect_uri": "", "scope": "openid",
        }

    def tearDown(self):
        self.fake.close()

    def test_unconfigured_and_authorize(self):
        ok, msg = HaierAdapter({}).test()
        self.assertFalse(ok)
        self.assertIn("client_id", msg)
        ok, msg = HaierAdapter(self.cfg, self.ctx).test()
        self.assertFalse(ok)
        self.assertIn("尚未完成", msg)
        url = HaierAdapter(self.cfg, self.ctx).authorize_url("http://127.0.0.1:8765/api/oauth/haier/callback", "st-123")
        q = parse_qs(urlparse(url).query)
        self.assertTrue(url.startswith("https://account.haier.com/oauth/authorize?"))
        self.assertEqual(q["client_id"], ["cid"])
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["state"], ["st-123"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:8765/api/oauth/haier/callback"])
        self.assertEqual(q["scope"], ["openid"])

    def test_oauth_callback_saves_tokens(self):
        ad = HaierAdapter(self.cfg, self.ctx)
        with self.assertRaises(ValueError):
            ad.handle_oauth_callback({"error": ["access_denied"]}, "http://cb")
        with self.assertRaises(ValueError):
            ad.handle_oauth_callback({"state": ["s"]}, "http://cb")
        res = ad.handle_oauth_callback({"code": ["good-code"], "state": ["s"]}, "http://127.0.0.1:8765/api/oauth/haier/callback")
        self.assertTrue(res["ok"])
        self.assertEqual(ad.config["access_token"], "tok-1")
        self.assertEqual(ad.config["refresh_token"], "ref-1")
        self.assertTrue(self.saved and self.saved[-1][0] == "haier")
        self.assertEqual(self.saved[-1][1]["access_token"], "tok-1")
        form = self.token_calls[-1]
        self.assertEqual(form["grant_type"], "authorization_code")
        self.assertEqual(form["redirect_uri"], "http://127.0.0.1:8765/api/oauth/haier/callback")
        self.assertEqual(form["client_secret"], "csecret")

    def test_poll_execute_and_refresh_on_401(self):
        cfg = dict(self.cfg, access_token="tok-1", refresh_token="ref-1", expires_at=time.time() + 3600)
        ad = HaierAdapter(cfg, self.ctx)
        devices = {d.native_id: d for d in ad.poll()}
        self.assertEqual(set(devices), {"A1", "L1", "X1"})
        ac = devices["A1"]
        self.assertEqual(ac.id, "haier:A1")
        self.assertEqual(ac.category, "climate")
        self.assertEqual(ac.state["on_off"], True)
        self.assertEqual(ac.state["target_temp"], 26.0)
        self.assertEqual(ac.state["temperature"], 28.5)
        self.assertEqual(ac.state["hvac_mode"], "cool")
        self.assertEqual(ac.state["fan_speed"], "high")
        self.assertEqual(ac.state["power_w"], 900.0)
        self.assertIn("on_off", ac.capabilities)
        self.assertIn("power_w", ac.capabilities)
        light = devices["L1"]
        self.assertEqual(light.category, "light")
        self.assertEqual(light.state["on_off"], True)
        self.assertEqual(light.state["brightness"], 60)
        self.assertEqual(devices["X1"].category, "other")

        # 控制：空调开机且原状态为 off 时，补丁带 hvac_mode=cool
        ac.state["hvac_mode"] = "off"
        patch = ad.execute(ac, "on_off", True)
        self.assertEqual(patch, {"on_off": True, "hvac_mode": "cool"})
        cmd = [r for r in self.fake.json_requests("POST", "/devices/A1/commands")][-1]
        self.assertEqual(cmd["json"], {"capability": "on_off", "value": True})
        self.assertEqual(ad.execute(ac, "hvac_mode", "off"), {"hvac_mode": "off", "on_off": False})

        # 401 → refresh_token → 重试成功
        self.state["require_token"] = "tok-2"
        ad2 = HaierAdapter(dict(self.cfg, access_token="tok-1", refresh_token="ref-1", expires_at=time.time() + 3600), self.ctx)
        devices2 = ad2.poll()
        self.assertEqual(len(devices2), 3)
        self.assertEqual(ad2.config["access_token"], "tok-2")
        self.assertTrue(any(c.get("grant_type") == "refresh_token" for c in self.token_calls[-1:]))
        ok, msg = ad2.test()
        self.assertTrue(ok, msg)
        self.assertIn("3", msg)

    def test_core_oauth_flow_with_fake_haier(self):
        tmp = tempfile.TemporaryDirectory(prefix="homelens-haier-core-")
        store = Store(tmp.name)
        core = HomeCore(store, EventBus(), auto_start=True, poll_interval=0.15)
        try:
            core.set_platform("haier", enabled=False, config=self.cfg)
            url = core.begin_oauth("haier", "http://127.0.0.1:8765/api/oauth/haier/callback")
            state = parse_qs(urlparse(url).query)["state"][0]
            # state 不匹配被拒绝
            with self.assertRaises(ValueError):
                core.complete_oauth("haier", {"code": ["good-code"], "state": ["wrong"]})
            url2 = core.begin_oauth("haier", "http://127.0.0.1:8765/api/oauth/haier/callback")
            state = parse_qs(urlparse(url2).query)["state"][0]
            res = core.complete_oauth("haier", {"code": ["good-code"], "state": [state]})
            self.assertTrue(res["ok"])
            p = next(x for x in core.list_platforms() if x["id"] == "haier")
            self.assertTrue(p["enabled"])
            self.assertEqual(p["config"]["access_token"], "")
            self.assertIn("access_token", p["secrets_set"])
            self.assertIn("refresh_token", p["secrets_set"])
            self.assertTrue(wait_until(lambda: next(x for x in core.list_platforms() if x["id"] == "haier")["status"] == "connected", timeout=5))
            data = core.list_devices()
            self.assertEqual(data["summary"]["by_platform"].get("haier"), 3)
            self.assertEqual(data["summary"]["total"], 15)
            # 用 OAuth 后的令牌控制
            dev = core.execute("haier:A1", "target_temp", 25)
            self.assertEqual(dev["state"]["target_temp"], 25)
            # 非 OAuth 平台调用 begin_oauth 报错
            with self.assertRaises(ValueError):
                core.begin_oauth("ha", "http://x/cb")
        finally:
            core.stop()
            tmp.cleanup()


class PowerLensAdapterTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {
            "app": "PowerLens", "version": "0.1.0", "node_id": "node-abc", "hostname": "DESKTOP-TEST",
            "platform": "windows", "platform_label": "Windows 11",
            "power": {"total_w": 75.5, "fidelity": "estimated", "source": "psutil"},
            "cpu": {"percent": 23.5, "temp_c": 61.2},
            "memory": {"percent": 41.0},
            "gpu": {"util_percent": 12.0},
            "net": {"down_mbps": 1.5, "up_mbps": 0.2},
        }

        def respond(method, path, headers, body):
            if method == "GET" and path == "/api/snapshot":
                return 200, self.snapshot, "application/json"
            if method == "GET" and path == "/api/broken":
                return 500, {"error": "boom"}, "application/json"
            return 404, {"error": "not found"}, "application/json"

        self.fake = FakeHTTP(respond)

    def tearDown(self):
        self.fake.close()

    def test_parse_hosts(self):
        self.assertEqual(parse_hosts("192.168.1.10:8765, 192.168.1.11\n192.168.1.12"), [("192.168.1.10", 8765), ("192.168.1.11", 8765), ("192.168.1.12", 8765)])
        self.assertEqual(parse_hosts(""), [])
        self.assertEqual(parse_hosts("bad:port"), [])

    def test_poll_map_and_test(self):
        ad = PowerLensAdapter({"hosts": f"127.0.0.1:{self.fake.port}", "discover": False})
        devs = ad.poll()
        self.assertEqual(len(devs), 1)
        d = devs[0]
        self.assertEqual(d.id, "powerlens:node-abc")
        self.assertEqual(d.name, "DESKTOP-TEST")
        self.assertEqual(d.category, "computer")
        self.assertEqual(d.state, {"power_w": 75.5, "temperature": 61.2})
        self.assertEqual(d.capabilities, ["power_w", "temperature"])
        self.assertEqual(d.vendor_extras["cpu_percent"], 23.5)
        self.assertEqual(d.vendor_extras["gpu_percent"], 12.0)
        self.assertEqual(d.vendor_extras["power_fidelity"], "estimated")
        self.assertEqual(d.model, "Windows 11")
        ok, msg = ad.test()
        self.assertTrue(ok)
        self.assertIn("75.5 W", msg)
        with self.assertRaises(ValueError):
            ad.execute(d, "on_off", True)

    def test_unreachable_and_empty(self):
        ad = PowerLensAdapter({"hosts": "127.0.0.1:1", "discover": False})
        with self.assertRaises(RuntimeError):
            ad.poll()
        ok, msg = ad.test()
        self.assertFalse(ok)
        self.assertTrue(msg)
        empty = PowerLensAdapter({"hosts": "", "discover": False})
        self.assertEqual(empty.poll(), [])
        ok, msg = empty.test()
        self.assertFalse(ok)
        self.assertIn("未发现", msg)

    def test_udp_discovery_and_poll(self):
        udp_port = free_udp_port()
        beacon = {"app": "PowerLens", "node_id": "node-abc", "name": "书房主机", "http_port": self.fake.port, "platform": "linux", "platform_label": "Linux", "version": "0.1.0"}
        stop = threading.Event()

        def responder():
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("127.0.0.1", 0))
                while not stop.is_set():
                    time.sleep(0.05)
                    s.sendto(json.dumps(beacon).encode(), ("127.0.0.1", udp_port))
            except OSError:
                pass
            finally:
                s.close()

        t = threading.Thread(target=responder, daemon=True)
        t.start()
        try:
            time.sleep(0.1)
            nodes = discover_nodes(udp_port, timeout=1.2)
            self.assertEqual(len(nodes), 1)
            self.assertEqual(nodes[0]["node_id"], "node-abc")
            self.assertEqual(nodes[0]["name"], "书房主机")
            self.assertEqual(nodes[0]["port"], self.fake.port)
            ad = PowerLensAdapter({"hosts": "", "discover": True, "udp_port": udp_port, "discover_timeout": 1.0})
            ad.start()
            try:
                devs = ad.poll()
                self.assertEqual(len(devs), 1)
                self.assertEqual(devs[0].id, "powerlens:node-abc")
                self.assertEqual(ad.status_detail()["targets"], 1)
            finally:
                ad.stop()
        finally:
            stop.set()
            t.join(timeout=2)

    def test_core_integrates_powerlens_total(self):
        tmp = tempfile.TemporaryDirectory(prefix="homelens-pl-core-")
        store = Store(tmp.name)
        core = HomeCore(store, EventBus(), auto_start=True, poll_interval=0.15)
        try:
            self.assertTrue(wait_until(lambda: next(p for p in core.list_platforms() if p["id"] == "demo")["status"] == "connected", timeout=5))
            core.set_platform("powerlens", enabled=True, config={"hosts": f"127.0.0.1:{self.fake.port}", "discover": False})
            self.assertTrue(wait_until(lambda: next(p for p in core.list_platforms() if p["id"] == "powerlens")["status"] == "connected", timeout=5))
            data = core.list_devices()
            self.assertEqual(data["summary"]["total"], 13)
            self.assertEqual(data["summary"]["power_w_total"], 2096.5)
            node = next(d for d in data["devices"] if d["platform"] == "powerlens")
            self.assertEqual(node["category"], "computer")
            self.assertEqual(node["state"]["power_w"], 75.5)
            with self.assertRaises(Exception):
                core.execute(node["id"], "on_off", True)
        finally:
            core.stop()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()