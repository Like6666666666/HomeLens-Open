"""从 floorplan.json 生成户型壳体 GLB：地板、带门窗洞口的墙体、窗玻璃。"""
from __future__ import annotations

import math
from typing import Any

from .glb import Color, MeshBuilder, hex_color

WALL_COLOR = "#e7e2d8"
WALL_TOP = "#cfc9bd"
WINDOW_GLASS = "#8fd3f0"
WINDOW_FRAME = "#5f6b78"
WOOD_FLOORS = ["#b98f66", "#c49a70", "#ad8660", "#bd9169", "#c79e75"]
TILE_FLOORS = ["#8e9dab", "#98a7b5", "#8695a3"]


def _is_tile_room(name: str) -> bool:
    return any(k in name for k in ("厨", "卫", "浴", "阳台", "kitchen", "bath", "toilet", "shower", "balcony"))


def _ccw_xz(points: list[list[float]]) -> list[tuple[float, float]]:
    pts = [(float(p[0]), float(p[1])) for p in points]
    area = 0.0
    for i, (x1, z1) in enumerate(pts):
        x2, z2 = pts[(i + 1) % len(pts)]
        area += x1 * z2 - x2 * z1
    if area < 0:
        pts.reverse()
    return pts


def _point_in_tri(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
    def cross(u: tuple[float, float], v: tuple[float, float], w: tuple[float, float]) -> float:
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    d1, d2, d3 = cross(a, b, p), cross(b, c, p), cross(c, a, p)
    has_neg = (d1 < -1e-9) or (d2 < -1e-9) or (d3 < -1e-9)
    has_pos = (d1 > 1e-9) or (d2 > 1e-9) or (d3 > 1e-9)
    return not (has_neg and has_pos)


def triangulate_polygon(points: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    """耳切法三角剖分简单多边形（CCW 顺序），返回顶点索引三元组。"""
    pts = list(points)
    n = len(pts)
    if n < 3:
        return []
    idx = list(range(n))
    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(idx) > 3 and guard < 5000:
        guard += 1
        ear_found = False
        m = len(idx)
        for i in range(m):
            i0, i1, i2 = idx[(i - 1) % m], idx[i], idx[(i + 1) % m]
            a, b, c = pts[i0], pts[i1], pts[i2]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-9:  # 凹点或共线，不是耳朵
                continue
            contains = False
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                if _point_in_tri(pts[j], a, b, c):
                    contains = True
                    break
            if contains:
                continue
            tris.append((i0, i1, i2))
            idx.pop(i)
            ear_found = True
            break
        if not ear_found:
            # 退化多边形：兜底扇形
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
            return tris
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


def _add_floor_polygon(b: MeshBuilder, polygon: list[list[float]], y: float, thickness: float, color: str | Color) -> None:
    pts = _ccw_xz(polygon)
    tris = triangulate_polygon(pts)
    col = hex_color(color)
    # 顶面与底面
    for sign, yy in ((1, y), (-1, y - thickness)):
        part_pos: list[tuple[float, float, float]] = []
        part_norm: list[tuple[float, float, float]] = []
        part_idx: list[int] = []
        for (i0, i1, i2) in tris:
            a, b_, c = pts[i0], pts[i1], pts[i2]
            # (a,b,c) 在 x-z 平面上；绕序使法线朝 +Y（顶面）或 -Y（底面）
            normal_y = (b_[1] - a[1]) * (c[0] - a[0]) - (b_[0] - a[0]) * (c[1] - a[1])
            order = [(a, b_, c), (a, c, b_)]
            if sign > 0:
                chosen = order[0] if normal_y > 0 else order[1]
            else:
                chosen = order[0] if normal_y < 0 else order[1]
            base = len(part_pos)
            for (px, pz) in chosen:
                part_pos.append((round(px, 5), round(yy, 5), round(pz, 5)))
                part_norm.append((0.0, float(sign), 0.0))
            part_idx += [base, base + 1, base + 2]
        from .glb import Part
        b.parts.append(Part(positions=part_pos, normals=part_norm, indices=part_idx, color=col))


def _add_wall_piece(b: MeshBuilder, x0: float, z0: float, ux: float, uz: float, ry: float,
                    s_start: float, length: float, y0: float, y1: float, thickness: float, color: str) -> None:
    if length <= 1e-4 or y1 - y0 <= 1e-4:
        return
    s_mid = s_start + length / 2.0
    cx = x0 + ux * s_mid
    cz = z0 + uz * s_mid
    b.add_box(cx, (y0 + y1) / 2.0, cz, length, y1 - y0, thickness, color, ry=ry)


def build_shell(floorplan: dict[str, Any]) -> bytes:
    """把 floorplan（rooms + walls + openings）构建成单个 GLB。"""
    b = MeshBuilder("house_shell")
    rooms = floorplan.get("rooms", [])
    for i, room in enumerate(rooms):
        poly = room.get("polygon") or []
        if len(poly) < 3:
            continue
        if _is_tile_room(str(room.get("name", ""))):
            col = TILE_FLOORS[i % len(TILE_FLOORS)]
        else:
            col = WOOD_FLOORS[i % len(WOOD_FLOORS)]
        _add_floor_polygon(b, poly, 0.0, 0.12, col)
        # 踢脚线（在地板外沿加一圈低矮深色边）——用房间多边形逐边生成
        pts = _ccw_xz(poly)
        for j in range(len(pts)):
            ax, az = pts[j]
            bx, bz = pts[(j + 1) % len(pts)]
            dx, dz = bx - ax, bz - az
            seg_len = math.hypot(dx, dz)
            if seg_len < 0.05:
                continue
            ry = math.degrees(math.atan2(-dz / seg_len, dx / seg_len))
            b.add_box((ax + bx) / 2, 0.05, (az + bz) / 2, seg_len, 0.10, 0.04, "#6d6154", ry=ry)

    for wall in floorplan.get("walls", []):
        x0, z0 = float(wall["start"][0]), float(wall["start"][1])
        x1, z1 = float(wall["end"][0]), float(wall["end"][1])
        dx, dz = x1 - x0, z1 - z0
        length = math.hypot(dx, dz)
        if length < 1e-6:
            continue
        ux, uz = dx / length, dz / length
        ry = math.degrees(math.atan2(-uz, ux))
        thickness = float(wall.get("thickness", 0.12))
        height = float(wall.get("height", 2.7))
        openings = sorted(wall.get("openings") or [], key=lambda o: float(o.get("offset", 0)))
        cursor = 0.0
        for op in openings:
            off = float(op.get("offset", 0))
            ow = float(op.get("width", 0.9))
            oh = float(op.get("height", 2.05))
            sill = float(op.get("sill", 0.0))
            otype = op.get("type", "door")
            # 洞口左侧整墙
            _add_wall_piece(b, x0, z0, ux, uz, ry, cursor, off - cursor, 0.0, height, thickness, WALL_COLOR)
            # 洞口下方（窗台）与上方（过梁）
            if sill > 0.001:
                _add_wall_piece(b, x0, z0, ux, uz, ry, off, ow, 0.0, sill, thickness, WALL_COLOR)
            top = sill + oh
            if top < height - 0.001:
                _add_wall_piece(b, x0, z0, ux, uz, ry, off, ow, top, height, thickness, WALL_COLOR)
            # 洞口边框 / 玻璃（略微嵌入墙体中心）
            mid_s = off + ow / 2.0
            cx, cz = x0 + ux * mid_s, z0 + uz * mid_s
            if otype == "window":
                b.add_box(cx, sill + oh / 2.0, cz, ow - 0.06, oh - 0.06, 0.025, WINDOW_GLASS, ry=ry)
                b.add_box(cx, sill + 0.025, cz, ow + 0.04, 0.05, thickness + 0.05, WINDOW_FRAME, ry=ry)
                b.add_box(cx, top - 0.025, cz, ow + 0.04, 0.05, thickness + 0.05, WINDOW_FRAME, ry=ry)
                for s_off in (off + 0.03, off + ow - 0.03):
                    fx, fz = x0 + ux * s_off, z0 + uz * s_off
                    b.add_box(fx, sill + oh / 2.0, fz, 0.05, oh, thickness + 0.05, WINDOW_FRAME, ry=ry)
                # 中梃
                b.add_box(cx, sill + oh / 2.0, cz, 0.04, oh - 0.06, thickness + 0.02, WINDOW_FRAME, ry=ry)
            elif otype == "door":
                # 门套：左右竖框 + 顶框
                for s_off in (off + 0.025, off + ow - 0.025):
                    fx, fz = x0 + ux * s_off, z0 + uz * s_off
                    b.add_box(fx, oh / 2.0, fz, 0.05, oh, thickness + 0.04, WINDOW_FRAME, ry=ry)
                b.add_box(cx, oh - 0.025, cz, ow, 0.05, thickness + 0.04, WINDOW_FRAME, ry=ry)
            cursor = max(cursor, off + ow)
        # 最后一个洞口右侧到墙尾
        _add_wall_piece(b, x0, z0, ux, uz, ry, cursor, length - cursor, 0.0, height, thickness, WALL_COLOR)
        # 墙顶压条（深一点的色，增加层次）
        b.add_box((x0 + x1) / 2.0, height + 0.012, (z0 + z1) / 2.0, length + thickness, 0.024, thickness + 0.02, WALL_TOP, ry=ry)

    return b.to_glb()