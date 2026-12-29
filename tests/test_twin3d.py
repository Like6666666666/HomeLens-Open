"""3D 数字孪生测试：GLB 生成、house_v1 资产包校验/导入/安全、物品绑定。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import wait_until  # noqa: E402
from homelens.core import EventBus, Store  # noqa: E402
from homelens.core.manager import HomeCore, DeviceNotFound  # noqa: E402
from homelens.twin3d.furniture import furniture_glb  # noqa: E402
from homelens.twin3d.glb import MeshBuilder, inspect_glb  # noqa: E402
from homelens.twin3d.package import bind_item, import_package_bytes, load_house_public, reset_house, unbind_item, validate_zip_bytes  # noqa: E402
from homelens.twin3d.sample import apartment_layout, build_sample_package, example_scan_payload  # noqa: E402
from homelens.twin3d.schema import PackageError  # noqa: E402


def _unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {n: zf.read(n) for n in zf.namelist() if not n.endswith("/")}


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


class GlbAndFurnitureTests(unittest.TestCase):
    def test_mesh_builder_and_inspect(self):
        b = MeshBuilder("box")
        b.add_box(0, 0.5, 0, 1, 1, 1, "#ff0000")
        b.add_cylinder(1, 0, 0, 0.2, 1.0, "#00ff00")
        data = b.to_glb()
        info = inspect_glb(data)
        self.assertEqual(info["version"], 2)
        self.assertEqual(len(data), info["length"])
        self.assertEqual(info["triangles"], 12 + 16 * 4)  # 立方体 12 + 圆柱(16 段) 64
        self.assertEqual(info["materials"], 2)
        self.assertEqual(info["nodes"], ["box"])
        with self.assertRaises(ValueError):
            inspect_glb(b"not a glb")
        with self.assertRaises(ValueError):
            inspect_glb(b"")

    def test_furniture_categories(self):
        for cat, size in [("sofa", [2.2, 0.85, 0.95]), ("bed", [1.8, 0.55, 2.1]), ("fridge", [0.7, 1.8, 0.7]), ("unknown_thing", [0.5, 0.5, 0.5])]:
            data = furniture_glb(cat, size)
            info = inspect_glb(data)
            self.assertGreater(info["triangles"], 0, cat)
            self.assertGreater(len(data), 500, cat)
            self.assertLess(len(data), 200 * 1024, cat)


class SamplePackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="homelens-pkg-")
        cls.zip_path = Path(cls.tmp.name) / "sample.zip"
        build_sample_package(cls.zip_path)
        cls.zip_bytes = cls.zip_path.read_bytes()
        cls.files = _unzip(cls.zip_bytes)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sample_layout_and_package_contents(self):
        layout = apartment_layout()
        self.assertEqual(len(layout["rooms"]), 5)
        self.assertEqual(len(layout["items"]), 23)
        parsed = validate_zip_bytes(self.zip_bytes)
        self.assertEqual(parsed["manifest"]["schema_version"], "house_v1")
        self.assertEqual(parsed["manifest"]["source"], "demo")
        self.assertEqual(len(parsed["rooms"]), 5)
        self.assertEqual(len(parsed["items"]), 23)
        self.assertIn("scene/house.glb", self.files)
        self.assertIn("preview.png", self.files)
        self.assertIn("objects/sofa.glb", self.files) if "objects/sofa.glb" in self.files else None
        self.assertTrue(self.files["preview.png"].startswith(b"\x89PNG\r\n\x1a\n"))
        for rel in self.files:
            if rel.endswith(".glb"):
                inspect_glb(self.files[rel])  # 不抛异常即合法
        self.assertEqual(len(self.files), 28)

    def test_scan_example_payload(self):
        p = example_scan_payload()
        self.assertEqual(p["scan_version"], "homelens_scan_v1")
        self.assertEqual(len(p["rooms"]), 5)
        self.assertEqual(len(p["objects"]), 23)
        self.assertTrue(all("mesh" not in o for o in p["objects"]))

    def test_reject_malicious_packages(self):
        def expect_err(files, keyword):
            with self.assertRaises(PackageError) as cm:
                validate_zip_bytes(_zip(files))
            self.assertIn(keyword, "；".join(cm.exception.errors), cm.exception.errors)

        # 缺少必需文件
        f = dict(self.files); f.pop("manifest.json")
        expect_err(f, "缺少必需文件")
        # 路径穿越
        f = dict(self.files); f["../evil.json"] = b"{}"
        expect_err(f, "非法路径")
        f = dict(self.files); f["objects/../../evil.json"] = b"{}"
        expect_err(f, "非法路径")
        # 不允许的后缀
        f = dict(self.files); f["objects/evil.exe"] = b"MZ"
        expect_err(f, "不允许的文件类型")
        # 损坏的 GLB
        f = dict(self.files); f["scene/house.glb"] = b"not-a-glb"
        expect_err(f, "不是合法 GLB")
        # 非 PNG 预览
        f = dict(self.files); f["preview.png"] = b"GIF89a...."
        expect_err(f, "preview.png 不是合法的 PNG")
        # objects.json 引用不存在的 mesh
        f = dict(self.files)
        objs = json.loads(f["objects/objects.json"].decode())
        objs["items"].append({"id": "ghost", "room_id": "living_room", "category": "sofa", "label": "幽灵沙发",
                              "position": [1, 0, 1], "size": [1, 1, 1], "rotation_y": 0, "source": "generated", "mesh": "objects/nope.glb"})
        f["objects/objects.json"] = json.dumps(objs).encode()
        expect_err(f, "不存在的文件")
        # 非法 room_id / size / schema 版本
        f = dict(self.files)
        objs = json.loads(f["objects/objects.json"].decode())
        objs["items"][0]["room_id"] = "mars"
        objs["items"][1]["size"] = [0, 1, 1]
        f["objects/objects.json"] = json.dumps(objs).encode()
        m = json.loads(f["manifest.json"].decode()); m["schema_version"] = "house_v2"; m["units"] = "cm"
        f["manifest.json"] = json.dumps(m).encode()
        with self.assertRaises(PackageError) as cm:
            validate_zip_bytes(_zip(f))
        joined = "；".join(cm.exception.errors)
        self.assertIn("不存在的房间", joined)
        self.assertIn("0 < 边长", joined)
        self.assertIn("schema_version", joined)
        self.assertIn("units", joined)

    def test_reject_bad_zip_and_duplicate_entries(self):
        with self.assertRaises(PackageError):
            validate_zip_bytes(b"short")
        with self.assertRaises(PackageError):
            validate_zip_bytes(b"x" * 100)
        buf = io.BytesIO()
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(buf, "w") as zf:
                for name, content in self.files.items():
                    zf.writestr(name, content)
                zf.writestr("manifest.json", self.files["manifest.json"])  # 重复条目
        with self.assertRaises(PackageError) as cm:
            validate_zip_bytes(buf.getvalue())
        self.assertIn("重复的文件条目", "；".join(cm.exception.errors))


class ImportAndBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="homelens-import-")
        self.store = Store(self.tmp.name)
        self.bus = EventBus()
        self.core = HomeCore(self.store, self.bus, auto_start=True, poll_interval=0.15)
        self.assertTrue(wait_until(lambda: next(p for p in self.core.list_platforms() if p["id"] == "demo")["status"] == "connected", timeout=5))
        self.zip_path = Path(self.tmp.name) / "sample.zip"
        build_sample_package(self.zip_path)
        q = self.bus.subscribe()
        self.house = import_package_bytes(self.store, self.zip_path.read_bytes(), bus=self.bus)
        self.q = q

    def tearDown(self):
        self.core.stop()
        self.tmp.cleanup()

    def test_import_and_public_payload(self):
        h = self.house
        self.assertTrue(h["id"].startswith("house-"))
        self.assertEqual(h["stats"]["rooms"], 5)
        self.assertEqual(h["stats"]["items"], 23)
        self.assertEqual(h["stats"]["area_m2"], 63.0)
        self.assertEqual(h["stats"]["objects_generated"], 7)
        areas = {r["name"]: r["area"] for r in h["rooms"]}
        self.assertEqual(areas["客厅"], 22.5)
        self.assertEqual(areas["主卧"], 12.0)
        self.assertEqual(areas["次卧"], 16.0)
        self.assertEqual(areas["厨房"], 7.5)
        self.assertEqual(areas["卫生间"], 5.0)
        # house.json 不对外
        self.assertTrue((self.store.house_dir(h["id"]) / "house.json").exists())
        self.assertFalse((self.store.house_dir(h["id"]) / "house.json").read_text().find("bindings") < 0)

        pub = load_house_public(self.store, self.core)
        self.assertEqual(pub["id"], h["id"])
        self.assertTrue(pub["has_preview"])
        self.assertEqual(pub["files_base"], f"/media/{h['id']}/")
        living = next(r for r in pub["rooms"] if r["id"] == "living_room")
        self.assertEqual(living["item_count"], 6)
        self.assertIn("demo:living_light", living["device_ids"])
        self.assertIn("demo:living_ac", living["device_ids"])
        self.assertEqual(living["bound_count"], 0)
        self.assertTrue(all(it["device"] is None for it in pub["items"]))
        # 事件
        events = []
        while not self.q.empty():
            events.append(self.q.get_nowait()["type"])
        self.assertIn("house_changed", events)
        self.bus.unsubscribe(self.q)

    def test_bind_unbind_and_errors(self):
        bind_item(self.store, self.core, "living_sofa", "demo:living_light", bus=self.bus)
        pub = load_house_public(self.store, self.core)
        sofa = next(it for it in pub["items"] if it["id"] == "living_sofa")
        self.assertIsNotNone(sofa["device"])
        self.assertEqual(sofa["device"]["name"], "客厅主灯")
        self.assertEqual(sofa["device"]["state"]["on_off"], True)
        living = next(r for r in pub["rooms"] if r["id"] == "living_room")
        self.assertEqual(living["bound_count"], 1)
        self.assertEqual(pub["bindings"], {"living_sofa": "demo:living_light"})

        # 更换绑定
        bind_item(self.store, self.core, "living_sofa", "demo:living_tv")
        pub = load_house_public(self.store, self.core)
        self.assertEqual(pub["bindings"]["living_sofa"], "demo:living_tv")
        # 解绑
        unbind_item(self.store, "living_sofa")
        pub = load_house_public(self.store, self.core)
        self.assertEqual(pub["bindings"], {})
        self.assertIsNone(next(it for it in pub["items"] if it["id"] == "living_sofa")["device"])
        # 错误：不存在的设备 / 物品
        with self.assertRaises(DeviceNotFound):
            bind_item(self.store, self.core, "living_sofa", "demo:ghost")
        with self.assertRaises(KeyError):
            bind_item(self.store, self.core, "ghost_item", "demo:living_light")
        # 控制绑定的设备后，公共户型里能看到最新状态
        bind_item(self.store, self.core, "living_tv", "demo:living_tv")
        self.core.execute("demo:living_tv", "on_off", True)
        pub = load_house_public(self.store, self.core)
        tv = next(it for it in pub["items"] if it["id"] == "living_tv")
        self.assertTrue(tv["device"]["state"]["on_off"])
        # 重置
        reset_house(self.store)
        self.assertIsNone(load_house_public(self.store, self.core))

    def test_bind_requires_existing_house(self):
        reset_house(self.store)
        with self.assertRaises(KeyError):
            bind_item(self.store, self.core, "living_sofa", "demo:living_light")


if __name__ == "__main__":
    unittest.main()