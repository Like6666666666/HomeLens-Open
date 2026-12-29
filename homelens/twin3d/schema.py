"""house_v1 标准资产包校验（纯标准库）。"""
from __future__ import annotations

import math
import posixpath
from typing import Any

SCHEMA_VERSION = "house_v1"
REQUIRED_FILES = ["manifest.json", "floorplan.json", "objects/objects.json", "scene/house.glb"]
ALLOWED_SUFFIXES = (".json", ".glb", ".png", ".jpg", ".jpeg", ".spz", ".ply")
MAX_ENTRIES = 600
MAX_UNCOMPRESSED_BYTES = 300 * 1024 * 1024
MAX_JSON_BYTES = 5 * 1024 * 1024
ALLOWED_SOURCES = {"detected", "generated", "library", "manual"}
ALLOWED_ITEM_SOURCES = {"detected", "generated", "library", "manual"}
ALLOWED_OPENING_TYPES = {"door", "window", "opening"}


class PackageError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("；".join(errors[:5]) + ("…" if len(errors) > 5 else ""))


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _is_vec(v: Any, n: int) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == n and all(_is_num(x) for x in v)


def safe_member_path(name: str) -> str | None:
    """校验 zip 内路径安全，返回规范化相对路径；非法返回 None。"""
    if not isinstance(name, str) or not name:
        return None
    if "\\" in name or name.startswith("/") or "\x00" in name:
        return None
    if ":" in name.split("/")[0]:
        return None
    norm = posixpath.normpath(name)
    if norm in (".", "") or norm.startswith("../") or norm == ".." or norm.startswith("/"):
        return None
    return norm


def validate_manifest(manifest: Any, errors: list[str]) -> None:
    if not isinstance(manifest, dict):
        errors.append("manifest.json 必须是 JSON 对象")
        return
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"manifest.schema_version 必须为 {SCHEMA_VERSION}（收到 {manifest.get('schema_version')!r}）")
    if not isinstance(manifest.get("name"), str) or not manifest.get("name", "").strip():
        errors.append("manifest.name 不能为空")
    if manifest.get("units") != "m":
        errors.append("manifest.units 必须为 \"m\"（单位：米）")
    if manifest.get("up_axis") != "Y":
        errors.append("manifest.up_axis 必须为 \"Y\"")
    if manifest.get("source") not in ("demo", "scan", "video", "manual"):
        errors.append("manifest.source 必须是 demo / scan / video / manual 之一")
    gen = manifest.get("generator")
    if not isinstance(gen, dict) or not gen.get("provider"):
        errors.append("manifest.generator.provider 不能为空")
    elif gen.get("provider") == "mock-mcp":
        # 允许，但要求明确标注为演示
        pass


def validate_floorplan(fp: Any, errors: list[str]) -> list[dict[str, Any]]:
    rooms_out: list[dict[str, Any]] = []
    if not isinstance(fp, dict):
        errors.append("floorplan.json 必须是 JSON 对象")
        return rooms_out
    rooms = fp.get("rooms")
    if not isinstance(rooms, list) or not rooms:
        errors.append("floorplan.rooms 必须是非空数组")
        return rooms_out
    if len(rooms) > 60:
        errors.append("floorplan.rooms 数量过多（上限 60）")
    seen: set[str] = set()
    for i, r in enumerate(rooms):
        tag = f"rooms[{i}]"
        if not isinstance(r, dict):
            errors.append(f"{tag} 必须是对象")
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or not rid.strip():
            errors.append(f"{tag}.id 不能为空")
            continue
        if rid in seen:
            errors.append(f"{tag}.id 重复：{rid}")
            continue
        seen.add(rid)
        name = r.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{tag}.name 不能为空")
            continue
        poly = r.get("polygon")
        if not isinstance(poly, list) or len(poly) < 3 or len(poly) > 64:
            errors.append(f"{rid}.polygon 需要 3~64 个 [x, z] 顶点")
            continue
        bad = False
        clean_poly: list[list[float]] = []
        for p in poly:
            if not _is_vec(p, 2):
                errors.append(f"{rid}.polygon 含非法顶点（需要 [x, z] 数字）")
                bad = True
                break
            clean_poly.append([float(p[0]), float(p[1])])
        if bad:
            continue
        # 面积（鞋带公式）
        area = 0.0
        for j, (x1, z1) in enumerate(clean_poly):
            x2, z2 = clean_poly[(j + 1) % len(clean_poly)]
            area += x1 * z2 - x2 * z1
        area = abs(area) / 2.0
        if area < 0.5:
            errors.append(f"{rid}.polygon 面积过小（{area:.2f} m²）")
            continue
        if area > 2000:
            errors.append(f"{rid}.polygon 面积过大（{area:.1f} m²）")
            continue
        height = r.get("height", 2.7)
        if not _is_num(height) or not (1.8 <= float(height) <= 5.0):
            errors.append(f"{rid}.height 需要在 1.8~5.0 米之间")
            continue
        for j in range(len(clean_poly)):
            a = clean_poly[j]
            b = clean_poly[(j + 1) % len(clean_poly)]
            if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
                errors.append(f"{rid}.polygon 存在重复相邻顶点")
                break
        rooms_out.append({"id": rid, "name": name.strip(), "polygon": clean_poly, "height": float(height)})

    walls = fp.get("walls", [])
    if walls is not None and not isinstance(walls, list):
        errors.append("floorplan.walls 必须是数组")
        walls = []
    if isinstance(walls, list) and len(walls) > 300:
        errors.append("floorplan.walls 数量过多（上限 300）")
    wall_ids: set[str] = set()
    for i, w in enumerate(walls or []):
        tag = f"walls[{i}]"
        if not isinstance(w, dict):
            errors.append(f"{tag} 必须是对象")
            continue
        wid = str(w.get("id") or f"wall_{i}")
        if wid in wall_ids:
            errors.append(f"{tag}.id 重复：{wid}")
            continue
        wall_ids.add(wid)
        start, end = w.get("start"), w.get("end")
        if not _is_vec(start, 2) or not _is_vec(end, 2):
            errors.append(f"{wid}.start/end 需要 [x, z] 数字")
            continue
        length = math.hypot(float(end[0]) - float(start[0]), float(end[1]) - float(start[1]))
        if length < 0.2:
            errors.append(f"{wid} 长度过短（{length:.2f} m）")
            continue
        thickness = w.get("thickness", 0.12)
        if not _is_num(thickness) or not (0.04 <= float(thickness) <= 0.6):
            errors.append(f"{wid}.thickness 需要在 0.04~0.6 米之间")
            continue
        height = w.get("height", 2.7)
        if not _is_num(height) or not (1.8 <= float(height) <= 5.0):
            errors.append(f"{wid}.height 需要在 1.8~5.0 米之间")
            continue
        openings = w.get("openings", [])
        if not isinstance(openings, list) or len(openings) > 20:
            errors.append(f"{wid}.openings 必须是不超过 20 项的数组")
            continue
        prev_end = 0.0
        clean_ops = []
        for j, op in enumerate(openings):
            otag = f"{wid}.openings[{j}]"
            if not isinstance(op, dict):
                errors.append(f"{otag} 必须是对象")
                continue
            otype = op.get("type", "door")
            if otype not in ALLOWED_OPENING_TYPES:
                errors.append(f"{otag}.type 非法（door/window/opening）")
                continue
            offset, width, oheight, sill = op.get("offset"), op.get("width"), op.get("height"), op.get("sill", 0.0)
            if not all(_is_num(x) for x in (offset, width, oheight, sill)):
                errors.append(f"{otag} 的 offset/width/height/sill 必须是数字")
                continue
            offset, width, oheight, sill = float(offset), float(width), float(oheight), float(sill)
            if offset < -1e-6 or width <= 0.05 or oheight <= 0.05 or sill < 0:
                errors.append(f"{otag} 尺寸非法")
                continue
            if offset + width > length + 1e-3:
                errors.append(f"{otag} 超出墙体长度（offset+width={offset + width:.2f} > {length:.2f}）")
                continue
            if sill + oheight > float(height) + 1e-3:
                errors.append(f"{otag} 顶部超过墙高（{sill + oheight:.2f} > {float(height):.2f}）")
                continue
            if offset < prev_end - 1e-3:
                errors.append(f"{otag} 与前一个洞口重叠")
                continue
            prev_end = offset + width
            clean_ops.append({"type": otype, "offset": round(offset, 3), "width": round(width, 3),
                              "height": round(oheight, 3), "sill": round(sill, 3)})
        wall_ids_clean = {
            "id": wid, "start": [float(start[0]), float(start[1])], "end": [float(end[0]), float(end[1])],
            "thickness": float(thickness), "height": float(height), "openings": clean_ops,
        }
        w.clear()
        w.update(wall_ids_clean)

    if not errors and rooms_out and not walls:
        errors.append("floorplan.walls 不能为空（至少需要外墙）")
    return rooms_out


def validate_objects(obj: Any, rooms: list[dict[str, Any]], member_paths: set[str], errors: list[str]) -> list[dict[str, Any]]:
    items_out: list[dict[str, Any]] = []
    if not isinstance(obj, dict):
        errors.append("objects/objects.json 必须是 JSON 对象")
        return items_out
    items = obj.get("items")
    if not isinstance(items, list):
        errors.append("objects.items 必须是数组")
        return items_out
    if len(items) > 1500:
        errors.append("objects.items 数量过多（上限 1500）")
    room_ids = {r["id"] for r in rooms}
    seen: set[str] = set()
    for i, it in enumerate(items):
        tag = f"items[{i}]"
        if not isinstance(it, dict):
            errors.append(f"{tag} 必须是对象")
            continue
        iid = it.get("id")
        if not isinstance(iid, str) or not iid.strip():
            errors.append(f"{tag}.id 不能为空")
            continue
        if iid in seen:
            errors.append(f"{tag}.id 重复：{iid}")
            continue
        seen.add(iid)
        rid = it.get("room_id")
        if rid not in room_ids:
            errors.append(f"{iid}.room_id 引用了不存在的房间：{rid!r}")
            continue
        label = it.get("label")
        if not isinstance(label, str) or not label.strip():
            errors.append(f"{iid}.label 不能为空")
            continue
        category = it.get("category")
        if not isinstance(category, str) or not category.strip():
            errors.append(f"{iid}.category 不能为空")
            continue
        pos, size = it.get("position"), it.get("size")
        if not _is_vec(pos, 3):
            errors.append(f"{iid}.position 需要 [x, y, z] 数字")
            continue
        if not _is_vec(size, 3) or any(float(s) <= 0 or float(s) > 20 for s in size):
            errors.append(f"{iid}.size 需要 3 个正数（0 < 边长 ≤ 20 米）")
            continue
        rot = it.get("rotation_y", 0.0)
        if not _is_num(rot):
            errors.append(f"{iid}.rotation_y 必须是数字")
            continue
        source = it.get("source", "generated")
        if source not in ALLOWED_ITEM_SOURCES:
            errors.append(f"{iid}.source 非法：{source!r}")
            continue
        mesh = it.get("mesh")
        if mesh is not None:
            if not isinstance(mesh, str):
                errors.append(f"{iid}.mesh 必须是字符串路径")
                continue
            norm = safe_member_path(mesh)
            if norm is None or not norm.endswith(".glb"):
                errors.append(f"{iid}.mesh 路径非法：{mesh!r}")
                continue
            if norm not in member_paths:
                errors.append(f"{iid}.mesh 引用了压缩包中不存在的文件：{mesh}")
                continue
            mesh = norm
        conf = it.get("confidence")
        if conf is not None and (not _is_num(conf) or not (0 <= float(conf) <= 1)):
            errors.append(f"{iid}.confidence 需要在 0~1 之间")
            continue
        bbox = it.get("bbox")
        if bbox is not None and (not isinstance(bbox, list) or len(bbox) != 6 or not all(_is_num(x) for x in bbox)):
            errors.append(f"{iid}.bbox 需要 6 个数字")
            continue
        items_out.append({
            "id": iid, "room_id": rid, "category": category.strip(), "label": label.strip(),
            "position": [float(x) for x in pos], "size": [float(x) for x in size],
            "rotation_y": float(rot), "mesh": mesh, "source": source,
            "confidence": float(conf) if conf is not None else None,
            "bbox": [float(x) for x in bbox] if bbox else None,
        })
    return items_out