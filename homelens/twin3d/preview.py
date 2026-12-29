"""用 Pillow 绘制 2D 户型预览图（PNG），作为 house_v1 资产包的 preview.png。"""
from __future__ import annotations

import io
import math
import os
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .furniture import PALETTE

_FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "C:/Windows/Fonts/msyh.ttc",
]
_BOLD_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
] + _FONT_CANDIDATES

_ROOM_FILLS = ["#16283f", "#1b3049", "#1a2b45", "#203650", "#172a42"]


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (_BOLD_CANDIDATES if bold else _FONT_CANDIDATES):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex(c: str, alpha: int = 255) -> tuple[int, int, int, int]:
    s = c.lstrip("#")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), alpha)


def _item_polygon(item: dict[str, Any], scale: float, ox: float, oz: float) -> list[tuple[float, float]]:
    px, _py, pz = (item.get("position") or [0, 0, 0])[:3]
    w, _h, d = (item.get("size") or [0.5, 0.5, 0.5])[:3]
    ry = math.radians(float(item.get("rotation_y") or 0))
    c, s = math.cos(ry), math.sin(ry)
    pts = []
    for lx, lz in ((-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)):
        x = lx * c + lz * s
        z = -lx * s + lz * c
        pts.append((ox + (px + x) * scale, oz + (pz + z) * scale))
    return pts


def _poly_area(poly: list[list[float]]) -> float:
    total = 0.0
    for j, (x1, z1) in enumerate(poly):
        x2, z2 = poly[(j + 1) % len(poly)]
        total += x1 * z2 - x2 * z1
    return round(abs(total) / 2.0, 2)


def render_preview(rooms: list[dict[str, Any]], items: list[dict[str, Any]]) -> bytes:
    xs = [p[0] for r in rooms for p in r.get("polygon", [])]
    zs = [p[1] for r in rooms for p in r.get("polygon", [])]
    if not xs or not zs:
        xs, zs = [0.0, 8.0], [0.0, 6.0]
    min_x, max_x, min_z, max_z = min(xs), max(xs), min(zs), max(zs)
    span_x = max(1.0, max_x - min_x)
    span_z = max(1.0, max_z - min_z)
    scale = max(36.0, min(110.0, min(980.0 / span_x, 620.0 / span_z)))
    pad_l, pad_t, pad_r, pad_b = 70, 96, 70, 70
    W = int(span_x * scale + pad_l + pad_r)
    H = int(span_z * scale + pad_t + pad_b)
    img = Image.new("RGB", (W, H), "#0a1120")
    draw = ImageDraw.Draw(img, "RGBA")
    ox = pad_l + (span_x * scale - span_x * scale) / 2
    oz = pad_t

    # 网格（每米）
    grid_color = (120, 160, 200, 22)
    for gx in range(int(math.floor(min_x)), int(math.ceil(max_x)) + 1):
        px = ox + (gx - min_x) * scale
        draw.line([(px, oz), (px, oz + span_z * scale)], fill=grid_color, width=1)
    for gz in range(int(math.floor(min_z)), int(math.ceil(max_z)) + 1):
        pz = oz + (gz - min_z) * scale
        draw.line([(ox, pz), (ox + span_x * scale, pz)], fill=grid_color, width=1)

    total_area = 0.0
    for i, room in enumerate(rooms):
        poly = [(ox + (p[0] - min_x) * scale, oz + (p[1] - min_z) * scale) for p in room.get("polygon", [])]
        if len(poly) < 3:
            continue
        total_area += float(room.get("area") or _poly_area(room.get("polygon") or []))
        draw.polygon(poly, fill=_hex(_ROOM_FILLS[i % len(_ROOM_FILLS)]), outline=_hex("#4fd1c5"), width=3)

    # 物品
    for it in items:
        poly = _item_polygon(it, scale, ox - min_x * scale, oz - min_z * scale)
        col = PALETTE.get(it.get("category", ""), "#9aa5b1")
        draw.polygon(poly, fill=_hex(col, 210), outline=(255, 255, 255, 170), width=1)
        cx = sum(p[0] for p in poly) / 4
        cy = sum(p[1] for p in poly) / 4
        if it.get("label") and scale >= 46:
            f = _font(11)
            label = str(it["label"])
            tw = draw.textlength(label, font=f)
            draw.text((cx - tw / 2, cy - 7), label, font=f, fill=(255, 255, 255, 235))

    # 房间名
    f_room = _font(20, bold=True)
    f_sub = _font(13)
    for room in rooms:
        poly = room.get("polygon", [])
        if not poly:
            continue
        cx = sum(p[0] for p in poly) / len(poly)
        cz = sum(p[1] for p in poly) / len(poly)
        px, pz = ox + (cx - min_x) * scale, oz + (cz - min_z) * scale
        name = str(room.get("name", ""))
        tw = draw.textlength(name, font=f_room)
        sub = f"{float(room.get('area') or _poly_area(poly)):.1f} m²"
        sw = draw.textlength(sub, font=f_sub)
        bw = max(tw, sw) + 20
        draw.rounded_rectangle([px - bw / 2, pz - 26, px + bw / 2, pz + 26], radius=8, fill=(8, 16, 30, 185))
        draw.text((px - tw / 2, pz - 22), name, font=f_room, fill=(255, 255, 255, 250))
        draw.text((px - sw / 2, pz + 5), sub, font=f_sub, fill=(150, 205, 225, 240))

    # 标题与页脚
    draw.text((pad_l, 26), "HomeLens 户型预览", font=_font(28, bold=True), fill=(240, 246, 252, 255))
    title_w = draw.textlength("HomeLens 户型预览", font=_font(28, bold=True))
    draw.text((pad_l + title_w + 18, 38), f"{len(rooms)} 个房间 · {len(items)} 件物品 · {total_area:.1f} m²",
              font=_font(15), fill=(130, 170, 200, 255))
    draw.text((pad_l, H - 38), "house_v1 · 单位：米 · 由 HomeLens 自动生成（AI 生成模型为示意比例，可手动微调）",
              font=_font(12), fill=(110, 140, 170, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def write_preview(rooms: list[dict[str, Any]], items: list[dict[str, Any]], path: str) -> int:
    data = render_preview(rooms, items)
    with open(path, "wb") as f:
        f.write(data)
    return len(data)