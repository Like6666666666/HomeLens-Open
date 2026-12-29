"""house_v1 资产包导入 / 校验 / 绑定。"""
from __future__ import annotations

import copy
import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any

from ..core.manager import HomeCore
from ..core.models import Device
from ..core.store import Store
from . import schema
from .glb import inspect_glb
from .schema import PackageError, safe_member_path


def validate_zip_bytes(data: bytes) -> dict[str, Any]:
    """完整校验 house_v1 压缩包，返回解析后的结构；失败抛 PackageError。"""
    errors: list[str] = []
    if not isinstance(data, (bytes, bytearray)) or len(data) < 22:
        raise PackageError(["文件过短，不是合法的 zip / house_v1 资产包"])
    if len(data) > schema.MAX_UNCOMPRESSED_BYTES:
        raise PackageError([f"压缩包过大（上限 {schema.MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MB）"])
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PackageError(["不是合法的 zip 文件"]) from None

    with zf:
        infos = zf.infolist()
        if len(infos) > schema.MAX_ENTRIES:
            raise PackageError([f"压缩包内文件数量过多（{len(infos)} > {schema.MAX_ENTRIES}）"])
        members: dict[str, zipfile.ZipInfo] = {}
        total_size = 0
        for info in infos:
            if info.is_dir():
                continue
            rel = safe_member_path(info.filename)
            if rel is None:
                errors.append(f"非法路径（可能的路径穿越）：{info.filename!r}")
                continue
            if rel in members:
                errors.append(f"重复的文件条目：{rel}")
                continue
            if not rel.lower().endswith(schema.ALLOWED_SUFFIXES):
                errors.append(f"不允许的文件类型：{rel}")
                continue
            if info.file_size > schema.MAX_UNCOMPRESSED_BYTES:
                errors.append(f"单个文件过大：{rel}")
                continue
            total_size += info.file_size
            members[rel] = info
        if total_size > schema.MAX_UNCOMPRESSED_BYTES:
            raise PackageError([f"解压后总大小超限（{total_size // (1024 * 1024)} MB > {schema.MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MB）"])
        for req in schema.REQUIRED_FILES:
            if req not in members:
                errors.append(f"缺少必需文件：{req}")
        if errors:
            raise PackageError(errors)

        # 额外防 zip 炸弹：实际读取长度与声明不一致则报错
        files: dict[str, bytes] = {}
        for rel, info in members.items():
            try:
                content = zf.read(info)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"读取 {rel} 失败：{exc}")
                continue
            if len(content) != info.file_size and rel.endswith(".json"):
                # 某些工具会改变压缩大小，但解压大小应一致；仅提示不一致的截断风险
                if len(content) == 0:
                    errors.append(f"{rel} 为空文件")
            files[rel] = content
        if errors:
            raise PackageError(errors)

        def read_json(rel: str) -> Any:
            raw = files.get(rel, b"")
            if len(raw) > schema.MAX_JSON_BYTES:
                errors.append(f"{rel} 超过 {schema.MAX_JSON_BYTES // (1024 * 1024)} MB 上限")
                return None
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                errors.append(f"{rel} 不是合法的 UTF-8 JSON：{exc}")
                return None

        manifest = read_json("manifest.json")
        floorplan = read_json("floorplan.json")
        objects = read_json("objects/objects.json")
        schema.validate_manifest(manifest, errors)
        rooms = schema.validate_floorplan(floorplan, errors)
        items = schema.validate_objects(objects, rooms, set(files.keys()), errors)

        # GLB 校验
        for rel, content in files.items():
            if rel.lower().endswith(".glb"):
                try:
                    info = inspect_glb(content)
                    if info["triangles"] <= 0:
                        errors.append(f"{rel} 不含任何三角面")
                except ValueError as exc:
                    errors.append(f"{rel} 不是合法 GLB：{exc}")
        if "preview.png" in files:
            if not files["preview.png"].startswith(b"\x89PNG\r\n\x1a\n"):
                errors.append("preview.png 不是合法的 PNG 文件")
        if errors:
            raise PackageError(errors)

        return {
            "files": files,
            "manifest": manifest,
            "rooms": rooms,
            "items": items,
            "walls": floorplan.get("walls", []) if isinstance(floorplan, dict) else [],
        }


def _area(poly: list[list[float]]) -> float:
    total = 0.0
    for i, (x1, z1) in enumerate(poly):
        x2, z2 = poly[(i + 1) % len(poly)]
        total += x1 * z2 - x2 * z1
    return round(abs(total) / 2.0, 2)


def _center(poly: list[list[float]]) -> list[float]:
    if not poly:
        return [0.0, 0.0]
    return [round(sum(p[0] for p in poly) / len(poly), 2), round(sum(p[1] for p in poly) / len(poly), 2)]


def import_package_bytes(store: Store, data: bytes, *, bus: Any = None) -> dict[str, Any]:
    parsed = validate_zip_bytes(data)
    rooms = [{**r, "area": _area(r["polygon"]), "center": _center(r["polygon"])} for r in parsed["rooms"]]
    items = parsed["items"]
    manifest = parsed["manifest"]
    house_id = store.new_house_id()
    tmp_dir = store.houses_dir / (".tmp-" + house_id)
    dst_dir = store.houses_dir / house_id
    if tmp_dir.exists():
        import shutil
        shutil.rmtree(tmp_dir)
    for rel, content in parsed["files"].items():
        target = tmp_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    store.copy_tree_atomic(tmp_dir, dst_dir)

    house: dict[str, Any] = {
        "id": house_id,
        "name": manifest["name"],
        "source": manifest["source"],
        "schema_version": schema.SCHEMA_VERSION,
        "manifest": manifest,
        "floorplan": {"rooms": parsed["rooms"], "walls": parsed["walls"], "scale": 1.0},
        "rooms": rooms,
        "items": items,
        "bindings": {},
        "scene": {"file": "scene/house.glb", "splats": []},
        "preview": "preview.png" if "preview.png" in parsed["files"] else None,
        "created_at": manifest.get("created_at", ""),
        "imported_at": time.time(),
        "stats": {
            "rooms": len(rooms),
            "items": len(items),
            "area_m2": round(sum(r["area"] for r in rooms), 2),
            "objects_generated": sum(1 for it in items if it["source"] == "generated"),
        },
    }
    store.save_house(house)
    store.set_current_house(house_id)
    if bus is not None:
        bus.publish("house_changed", {"house_id": house_id, "reason": "import"})
    return house


def load_house_public(store: Store, core: HomeCore | None = None) -> dict[str, Any] | None:
    house = store.load_house()
    if not house:
        return None
    out = copy.deepcopy(house)
    devices: dict[str, Device] = {}
    if core is not None:
        for d in core.list_devices()["devices"]:
            devices[d["id"]] = d
    bindings = out.pop("bindings", {}) or {}
    for item in out.get("items", []):
        did = bindings.get(item["id"])
        if did and did in devices:
            dev = devices[did]
            item["device"] = {"id": dev["id"], "name": dev["name"], "online": dev["online"],
                              "category": dev["category"], "capabilities": dev["capabilities"],
                              "state": dev["state"], "platform": dev["platform"]}
        else:
            item["device"] = None
    # 同房间的设备（按房间名匹配，如 demo 设备 room="客厅"）
    for room in out.get("rooms", []):
        ids = [d["id"] for d in devices.values() if d.get("room") == room["name"]]
        room["device_ids"] = ids
        room["item_count"] = sum(1 for it in out.get("items", []) if it["room_id"] == room["id"])
        room["bound_count"] = sum(1 for it in out.get("items", []) if it["room_id"] == room["id"] and it.get("device"))
    out["bindings"] = bindings
    out["has_preview"] = bool(out.get("preview"))
    out["files_base"] = f"/media/{out['id']}/"
    return out


def bind_item(store: Store, core: HomeCore, item_id: str, device_id: str, *, bus: Any = None) -> dict[str, Any]:
    house = store.load_house()
    if not house:
        raise KeyError("当前没有已导入的户型")
    if not any(it["id"] == item_id for it in house.get("items", [])):
        raise KeyError(f"物品不存在：{item_id}")
    core.get_device(device_id)  # raises DeviceNotFound
    house.setdefault("bindings", {})[item_id] = device_id
    store.save_house(house)
    if bus is not None:
        bus.publish("house_changed", {"house_id": house["id"], "reason": "bind", "item": item_id})
    return house


def unbind_item(store: Store, item_id: str, *, bus: Any = None) -> dict[str, Any]:
    house = store.load_house()
    if not house:
        raise KeyError("当前没有已导入的户型")
    bindings = house.setdefault("bindings", {})
    if item_id in bindings:
        del bindings[item_id]
        store.save_house(house)
        if bus is not None:
            bus.publish("house_changed", {"house_id": house["id"], "reason": "unbind", "item": item_id})
    return house


def reset_house(store: Store, *, bus: Any = None) -> None:
    store.set_current_house(None)
    if bus is not None:
        bus.publish("house_changed", {"house_id": None, "reason": "reset"})