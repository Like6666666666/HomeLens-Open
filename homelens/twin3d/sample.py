"""示例户型数据（9m × 7m 三室一厅）与标准 house_v1 资产包构建。"""
from __future__ import annotations

import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any

from . import preview as preview_mod
from . import shell, schema
from .furniture import furniture_glb


def apartment_layout() -> dict[str, Any]:
    """返回示例户型的 rooms / walls / items（不含 mesh 字段）。"""
    rooms = [
        {"id": "living_room", "name": "客厅", "polygon": [[0, 0], [5, 0], [5, 4.5], [0, 4.5]], "height": 2.72},
        {"id": "master_bedroom", "name": "主卧", "polygon": [[5, 0], [9, 0], [9, 3], [5, 3]], "height": 2.72},
        {"id": "second_bedroom", "name": "次卧", "polygon": [[5, 3], [9, 3], [9, 7], [5, 7]], "height": 2.72},
        {"id": "kitchen", "name": "厨房", "polygon": [[0, 4.5], [3, 4.5], [3, 7], [0, 7]], "height": 2.72},
        {"id": "bathroom", "name": "卫生间", "polygon": [[3, 4.5], [5, 4.5], [5, 7], [3, 7]], "height": 2.72},
    ]

    def wall(wid: str, start: list[float], end: list[float], thickness: float, openings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {"id": wid, "start": start, "end": end, "thickness": thickness, "height": 2.72, "openings": openings or []}

    def op(otype: str, offset: float, width: float, height: float, sill: float = 0.0) -> dict[str, Any]:
        return {"type": otype, "offset": offset, "width": width, "height": height, "sill": sill}

    walls = [
        # 外墙
        wall("ext_north", [0, 0], [9, 0], 0.2, [op("window", 1.0, 2.0, 1.45, 0.85), op("window", 6.0, 2.0, 1.45, 0.85)]),
        wall("ext_east", [9, 0], [9, 7], 0.2, [op("window", 1.0, 1.8, 1.4, 0.9), op("window", 4.2, 1.6, 1.4, 0.9)]),
        wall("ext_south", [0, 7], [9, 7], 0.2, [op("window", 0.9, 1.3, 1.2, 1.0), op("window", 3.6, 0.9, 0.8, 1.3), op("window", 6.4, 1.8, 1.4, 0.9)]),
        wall("ext_west", [0, 0], [0, 7], 0.2, [op("window", 1.4, 1.8, 1.45, 0.85)]),
        # 内墙 + 门洞
        wall("int_x5_north", [5, 0], [5, 3], 0.1, [op("door", 1.85, 0.9, 2.05)]),
        wall("int_x5_mid", [5, 3], [5, 4.5], 0.1, [op("door", 0.25, 0.85, 2.05)]),
        wall("int_z3", [5, 3], [9, 3], 0.1),
        wall("int_z45_kitchen", [0, 4.5], [3, 4.5], 0.1, [op("door", 1.85, 0.85, 2.05)]),
        wall("int_z45_bath", [3, 4.5], [5, 4.5], 0.1, [op("door", 0.55, 0.8, 2.05)]),
        wall("int_x3", [3, 4.5], [3, 7], 0.1),
        wall("int_x5_south", [5, 4.5], [5, 7], 0.1),
    ]

    def item(iid: str, room: str, category: str, label: str, pos: list[float], size: list[float],
             ry: float = 0.0, source: str = "detected", conf: float | None = 0.9) -> dict[str, Any]:
        return {"id": iid, "room_id": room, "category": category, "label": label,
                "position": pos, "size": size, "rotation_y": ry, "source": source, "confidence": conf}

    items = [
        # 客厅
        item("living_sofa", "living_room", "sofa", "沙发", [1.55, 0, 0.78], [2.2, 0.85, 0.95], 0, "detected", 0.95),
        item("living_tv", "living_room", "tv", "电视", [1.55, 0, 4.05], [1.5, 1.0, 0.35], 180, "detected", 0.93),
        item("living_coffee_table", "living_room", "table", "茶几", [1.55, 0, 2.35], [1.1, 0.42, 0.6], 0, "detected", 0.88),
        item("living_floor_lamp", "living_room", "lamp", "落地灯", [4.3, 0, 0.55], [0.45, 1.55, 0.45], 0, "generated", 0.82),
        item("living_plant", "living_room", "plant", "绿植", [0.5, 0, 3.85], [0.55, 0.95, 0.55], 0, "detected", 0.79),
        item("living_ac", "living_room", "ac", "客厅空调", [4.78, 1.95, 1.3], [0.95, 0.3, 0.24], 270, "generated", 0.86),
        # 主卧
        item("master_bed", "master_bedroom", "bed", "双人床", [7.0, 0, 1.2], [1.8, 0.55, 2.0], 0, "detected", 0.96),
        item("master_nightstand_l", "master_bedroom", "nightstand", "床头柜", [5.8, 0, 0.45], [0.45, 0.5, 0.4], 0, "detected", 0.85),
        item("master_nightstand_r", "master_bedroom", "nightstand", "床头柜", [8.2, 0, 0.45], [0.45, 0.5, 0.4], 0, "detected", 0.85),
        item("master_lamp", "master_bedroom", "lamp", "台灯", [8.2, 0.5, 0.45], [0.26, 0.38, 0.26], 0, "generated", 0.8),
        item("master_wardrobe", "master_bedroom", "wardrobe", "衣柜", [6.25, 0, 2.72], [1.7, 2.0, 0.5], 180, "detected", 0.92),
        item("master_ac", "master_bedroom", "ac", "主卧空调", [8.78, 1.95, 1.4], [0.95, 0.3, 0.24], 270, "generated", 0.84),
        # 次卧
        item("second_bed", "second_bedroom", "bed", "单人床", [7.15, 0, 4.2], [1.3, 0.5, 2.0], 0, "detected", 0.95),
        item("second_desk", "second_bedroom", "desk", "书桌", [8.42, 0, 5.05], [1.0, 0.75, 1.6], 0, "detected", 0.9),
        item("second_chair", "second_bedroom", "chair", "椅子", [7.72, 0, 5.05], [0.5, 0.85, 0.5], 90, "detected", 0.87),
        item("second_wardrobe", "second_bedroom", "wardrobe", "衣柜", [7.0, 0, 6.68], [1.5, 1.95, 0.5], 180, "detected", 0.91),
        item("second_bookshelf", "second_bedroom", "bookshelf", "书架", [5.24, 0, 5.9], [1.2, 1.7, 0.32], 90, "generated", 0.78),
        # 厨房
        item("kitchen_counter", "kitchen", "counter", "橱柜", [1.35, 0, 6.62], [2.2, 0.9, 0.6], 180, "detected", 0.9),
        item("kitchen_fridge", "kitchen", "fridge", "冰箱", [2.55, 0, 4.98], [0.75, 1.85, 0.7], 0, "detected", 0.94),
        item("kitchen_sink", "kitchen", "sink", "水槽柜", [0.42, 0, 5.72], [0.9, 0.85, 0.55], 90, "generated", 0.81),
        # 卫生间
        item("bath_shower", "bathroom", "shower", "淋浴间", [3.5, 0, 6.25], [0.9, 2.0, 1.25], 0, "detected", 0.89),
        item("bath_toilet", "bathroom", "toilet", "马桶", [4.42, 0, 6.6], [0.42, 0.78, 0.68], 180, "detected", 0.93),
        item("bath_sink", "bathroom", "sink", "洗手台", [4.66, 0, 5.22], [0.75, 0.85, 0.5], 270, "generated", 0.83),
    ]
    return {"name": "示例三居室（9m × 7m）", "rooms": rooms, "walls": walls, "items": items}


def example_scan_payload() -> dict[str, Any]:
    """给「3D 扫描 JSON」上传用的示例（模拟 RoomPlan / ARCore 导出）。"""
    layout = apartment_layout()
    return {
        "scan_version": "homelens_scan_v1",
        "name": layout["name"],
        "scanner": "RoomPlan（示例数据）",
        "rooms": layout["rooms"],
        "walls": layout["walls"],
        "objects": [
            {k: it[k] for k in ("room_id", "category", "label", "position", "size", "rotation_y", "confidence")}
            for it in layout["items"]
        ],
    }


def write_zip_from_dir(src_dir: str | os.PathLike[str], out_path: str | os.PathLike[str]) -> Path:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, _dirs, files in os.walk(src_dir):
            for fn in sorted(files):
                full = Path(root) / fn
                rel = full.relative_to(src_dir).as_posix()
                zf.write(full, rel)
    return out


def build_package_from_parts(
    work_dir: str | os.PathLike[str],
    out_zip: str | os.PathLike[str],
    *,
    name: str,
    rooms: list[dict[str, Any]],
    walls: list[dict[str, Any]],
    items: list[dict[str, Any]],
    source: str,
    generator: dict[str, Any],
    object_builder: Any,
    extra_manifest: dict[str, Any] | None = None,
) -> Path:
    """把户型 + 物品写成完整 house_v1 目录并打包。

    object_builder(item, out_path) -> None：负责为每件物品写出 GLB。
    """
    work = Path(work_dir)
    (work / "scene").mkdir(parents=True, exist_ok=True)
    (work / "objects").mkdir(parents=True, exist_ok=True)

    floorplan = {"rooms": rooms, "walls": walls, "scale": 1.0}
    shell_bytes = shell.build_shell(floorplan)
    (work / "scene" / "house.glb").write_bytes(shell_bytes)

    out_items: list[dict[str, Any]] = []
    for it in items:
        clean = {k: it[k] for k in ("id", "room_id", "category", "label", "position", "size", "rotation_y", "source", "confidence") if k in it}
        clean.setdefault("rotation_y", 0.0)
        clean.setdefault("source", "generated")
        clean.setdefault("confidence", None)
        mesh_rel = f"objects/{clean['id']}.glb"
        object_builder(clean, work / mesh_rel)
        clean["mesh"] = mesh_rel
        out_items.append(clean)

    (work / "floorplan.json").write_text(json.dumps(floorplan, ensure_ascii=False, indent=2), encoding="utf-8")
    (work / "objects" / "objects.json").write_text(json.dumps({"items": out_items}, ensure_ascii=False, indent=2), encoding="utf-8")
    (work / "preview.png").write_bytes(preview_mod.render_preview(rooms, out_items))

    room_dicts = [{**r, "area": _area(r["polygon"])} for r in rooms]
    manifest = {
        "schema_version": schema.SCHEMA_VERSION,
        "house_id": "house-" + time.strftime("%Y%m%d-%H%M%S"),
        "name": name,
        "units": "m",
        "up_axis": "Y",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": source,
        "generator": generator,
        "stats": {"rooms": len(rooms), "items": len(out_items)},
        "license_note": "AI 程序化生成的家具/家电模型为示意比例（L2），可导入后手动微调。",
    }
    if extra_manifest:
        manifest.update(extra_manifest)
    (work / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return write_zip_from_dir(work, out_zip)


def _area(poly: list[list[float]]) -> float:
    total = 0.0
    for i, (x1, z1) in enumerate(poly):
        x2, z2 = poly[(i + 1) % len(poly)]
        total += x1 * z2 - x2 * z1
    return round(abs(total) / 2.0, 2)


def builtin_object_builder(item: dict[str, Any], out_path: Path) -> None:
    out_path.write_bytes(furniture_glb(item["category"], item["size"]))


def build_sample_package(out_path: str | os.PathLike[str], *, source: str = "demo",
                         provider: str = "builtin", job_id: str | None = None) -> Path:
    layout = apartment_layout()
    work = Path(str(out_path) + ".work")
    if work.exists():
        import shutil
        shutil.rmtree(work)
    generator: dict[str, Any] = {"provider": provider, "tool": "builtin.furniture" if provider == "builtin" else "generate_object",
                                 "mode": "procedural", "job_id": job_id}
    out = build_package_from_parts(
        work, out_path, name=layout["name"], rooms=layout["rooms"], walls=layout["walls"], items=layout["items"],
        source=source, generator=generator, object_builder=builtin_object_builder,
    )
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    return out