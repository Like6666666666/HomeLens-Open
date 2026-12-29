"""绘制 2D 户型预览图（PNG），作为 house_v1 资产包的 preview.png。

优先用 Pillow 渲染（文字 / 抗锯齿更完整）；Pillow 只是可选依赖——缺失或加载失败时
退回纯 Python 栅格化（矩形 / 多边形填充，无文字），保证 Android APK 等受限环境仍能启动服务。
"""
from __future__ import annotations

import io
import math
import os
import struct
import sys
import zlib
from typing import Any


def _android_runtime() -> bool:
    return bool(
        os.environ.get("HOMELENS_ANDROID_BRIDGE") == "1"
        or os.environ.get("ANDROID_ROOT")
        or os.environ.get("ANDROID_DATA")
        or "android" in sys.platform.lower()
    )


if _android_runtime():
    # Android：Pillow 完全懒加载，import 本模块绝不触碰 PIL；
    # 首次真正渲染 2D 预览时才导入，失败则退回纯 Python 渲染。
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]
    _pil_state = 0  # 0=未尝试 1=可用 -1=不可用

    def _load_pil() -> bool:
        global Image, ImageDraw, ImageFont, _pil_state
        if _pil_state != 0:
            return _pil_state > 0
        try:
            from PIL import Image as _Image, ImageDraw as _ImageDraw, ImageFont as _ImageFont
        except Exception:  # noqa: BLE001 - 缺失/加载失败时降级为纯 Python 渲染
            _pil_state = -1
            return False
        Image, ImageDraw, ImageFont = _Image, _ImageDraw, _ImageFont
        _pil_state = 1
        return True
else:
    # 桌面端（.exe / .dmg / CLI）：保持原逻辑，模块导入时直接加载 Pillow
    from PIL import Image, ImageDraw, ImageFont  # type: ignore[no-redef]

    _pil_state = 1

    def _load_pil() -> bool:
        return True


from .furniture import PALETTE

_FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    # Android（含 HarmonyOS 4.x / ColorOS 等 AOSP 兼容系统）自带中文字体
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/DroidSansFallbackFull.ttf",
    "/system/fonts/DroidSansFallback.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "C:/Windows/Fonts/msyh.ttc",
]
_BOLD_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
] + _FONT_CANDIDATES

_ROOM_FILLS = ["#16283f", "#1b3049", "#1a2b45", "#203650", "#172a42"]


def _font(size: int, bold: bool = False) -> Any:
    if ImageFont is None:
        return None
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


def _layout(rooms: list[dict[str, Any]]) -> tuple[float, float, float, float, float, float, float, int, int, int, int]:
    """计算画布尺寸与比例：返回 (min_x, max_x, min_z, max_z, span_x, span_z, scale, W, H, pad_l, pad_t)。"""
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
    return min_x, max_x, min_z, max_z, span_x, span_z, scale, W, H, pad_l, pad_t


def _png_encode(width: int, height: int, pixels: bytearray) -> bytes:
    """把 W×H×3 的 RGB 像素缓冲编码为 PNG（filter=0，zlib 压缩）。"""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += pixels[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")


def _plain_fill_polygon(pixels: bytearray, W: int, H: int, pts: list[tuple[float, float]],
                        rgb: tuple[int, int, int], alpha: int = 255) -> None:
    """纯 Python 扫描线多边形填充（带 alpha 混合）。"""
    if len(pts) < 3:
        return
    ys = [p[1] for p in pts]
    top = max(0, int(math.floor(min(ys))))
    bot = min(H - 1, int(math.ceil(max(ys))))
    n = len(pts)
    inv = 255 - alpha
    r, g, b = rgb
    for y in range(top, bot + 1):
        yc = y + 0.5
        xs = []
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            if (y1 <= yc < y2) or (y2 <= yc < y1):
                xs.append(x1 + (yc - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        row = y * W * 3
        for j in range(0, len(xs) - 1, 2):
            xa = max(0, int(math.ceil(xs[j] - 0.5)))
            xb = min(W - 1, int(math.floor(xs[j + 1] - 0.5)))
            for x in range(xa, xb + 1):
                o = row + x * 3
                if alpha >= 255:
                    pixels[o], pixels[o + 1], pixels[o + 2] = r, g, b
                else:
                    pixels[o] = (r * alpha + pixels[o] * inv) // 255
                    pixels[o + 1] = (g * alpha + pixels[o + 1] * inv) // 255
                    pixels[o + 2] = (b * alpha + pixels[o + 2] * inv) // 255


def _render_preview_plain(rooms: list[dict[str, Any]], items: list[dict[str, Any]]) -> bytes:
    """无 Pillow 的降级渲染：只有网格 / 房间与物品色块，不含文字。"""
    min_x, max_x, min_z, max_z, span_x, span_z, scale, W, H, pad_l, pad_t = _layout(rooms)
    ox, oz = float(pad_l), float(pad_t)
    pixels = bytearray(bytes((10, 17, 32)) * (W * H))
    grid = (120, 160, 200)
    grid_a = 22
    for gx in range(int(math.floor(min_x)), int(math.ceil(max_x)) + 1):
        px = int(round(ox + (gx - min_x) * scale))
        if 0 <= px < W:
            for y in range(int(oz), min(H, int(oz + span_z * scale) + 1)):
                o = (y * W + px) * 3
                for k, c in enumerate(grid):
                    pixels[o + k] = (c * grid_a + pixels[o + k] * (255 - grid_a)) // 255
    for gz in range(int(math.floor(min_z)), int(math.ceil(max_z)) + 1):
        pz = int(round(oz + (gz - min_z) * scale))
        if 0 <= pz < H:
            for x in range(int(ox), min(W, int(ox + span_x * scale) + 1)):
                o = (pz * W + x) * 3
                for k, c in enumerate(grid):
                    pixels[o + k] = (c * grid_a + pixels[o + k] * (255 - grid_a)) // 255
    for i, room in enumerate(rooms):
        poly = [(ox + (p[0] - min_x) * scale, oz + (p[1] - min_z) * scale) for p in room.get("polygon", [])]
        if len(poly) < 3:
            continue
        _plain_fill_polygon(pixels, W, H, poly, _hex(_ROOM_FILLS[i % len(_ROOM_FILLS)])[:3])
    for it in items:
        poly = _item_polygon(it, scale, ox - min_x * scale, oz - min_z * scale)
        col = _hex(PALETTE.get(it.get("category", ""), "#9aa5b1"))[:3]
        _plain_fill_polygon(pixels, W, H, poly, col, 210)
    return _png_encode(W, H, pixels)


def render_preview(rooms: list[dict[str, Any]], items: list[dict[str, Any]]) -> bytes:
    if not _load_pil() or Image is None or ImageDraw is None:
        return _render_preview_plain(rooms, items)
    min_x, max_x, min_z, max_z, span_x, span_z, scale, W, H, pad_l, pad_t = _layout(rooms)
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