"""程序化家具 / 家电 GLB 生成器（内置「3D 生成器」与 Mock 3D MCP 共用）。

每个函数接收 (w, h, d) 米制尺寸，输出原点在底部中心、Y 向上的 MeshBuilder。
它不追求照片级，而是给出比例合理、可辨认、带区分配色的 L2 级模型。
"""
from __future__ import annotations

from .glb import MeshBuilder

PALETTE: dict[str, str] = {
    "sofa": "#66809f", "bed": "#8b6f5a", "table": "#b08968", "chair": "#7d8b99",
    "tv": "#252c38", "ac": "#e8ecf0", "fridge": "#d6dde5", "lamp": "#f0c96a",
    "wardrobe": "#9b7b5c", "sink": "#dfe5ea", "toilet": "#f1f3f5", "shower": "#a9d6e5",
    "counter": "#c2ad94", "nightstand": "#8b6f5a", "desk": "#b08968", "plant": "#4f9d69",
    "washing_machine": "#dfe5ea", "water_heater": "#e5e8ec", "bookshelf": "#8f6f52",
    "default": "#9aa5b1",
}

CATEGORY_LABELS_ZH = {
    "sofa": "沙发", "bed": "床", "table": "餐桌", "chair": "椅子", "tv": "电视",
    "ac": "空调", "fridge": "冰箱", "lamp": "落地灯", "wardrobe": "衣柜", "sink": "洗手台",
    "toilet": "马桶", "shower": "淋浴间", "counter": "橱柜", "nightstand": "床头柜",
    "desk": "书桌", "plant": "绿植", "washing_machine": "洗衣机", "water_heater": "热水器",
    "bookshelf": "书架", "default": "物品",
}


def object_color(category: str, override: str | None = None) -> str:
    return override or PALETTE.get(category, PALETTE["default"])


def build_furniture(category: str, size: list[float] | tuple[float, float, float],
                    color: str | None = None, name: str | None = None) -> MeshBuilder:
    w, h, d = (max(0.1, float(size[0])), max(0.1, float(size[1])), max(0.1, float(size[2])))
    cat = category if category in PALETTE else "default"
    base = object_color(cat, color)
    b = MeshBuilder(name or cat)

    if cat == "sofa":
        dark = "#4f6683"
        b.add_box(0, 0.2, 0, w, 0.28, d, dark)
        b.add_box(0, 0.42, -d / 2 + 0.11, w, 0.42, 0.22, base)         # 靠背
        b.add_box(-w / 2 + 0.1, 0.36, 0, 0.2, 0.44, d, base)          # 扶手
        b.add_box(w / 2 - 0.1, 0.36, 0, 0.2, 0.44, d, base)
        cw = (w - 0.44) / 2
        b.add_box(-cw / 2 - 0.02, 0.37, 0.03, cw, 0.12, d - 0.3, "#8da6c4")
        b.add_box(cw / 2 + 0.02, 0.37, 0.03, cw, 0.12, d - 0.3, "#8da6c4")
        b.add_box(-w / 2 + 0.14, 0.63, d / 2 - 0.03, 0.16, 0.28, 0.05, "#8da6c4")
        b.add_box(w / 2 - 0.14, 0.63, d / 2 - 0.03, 0.16, 0.28, 0.05, "#8da6c4")
    elif cat == "bed":
        mattress = "#ece6da"
        b.add_box(0, 0.12, 0, w, 0.24, d, base)                        # 床架
        b.add_box(0, 0.34, 0.02, w - 0.08, 0.22, d - 0.12, mattress)    # 床垫
        b.add_box(0, h / 2, -d / 2 + 0.06, w, h, 0.12, "#6d5546")       # 床头板
        pw = (w - 0.3) / 2
        b.add_box(-pw / 2 - 0.02, 0.50, -d / 2 + 0.36, pw, 0.12, 0.36, "#ffffff")
        b.add_box(pw / 2 + 0.02, 0.50, -d / 2 + 0.36, pw, 0.12, 0.36, "#ffffff")
        b.add_box(0, 0.47, d / 2 - d * 0.3, w - 0.06, 0.08, d * 0.5, "#4e7c9b")  # 被子
    elif cat == "table":
        b.add_box(0, h - 0.03, 0, w, 0.06, d, base)
        for sx in (-1, 1):
            for sz in (-1, 1):
                b.add_box(sx * (w / 2 - 0.07), (h - 0.06) / 2, sz * (d / 2 - 0.07), 0.07, h - 0.06, 0.07, "#6b4f3a")
    elif cat == "chair":
        seat = "#9fb0c0"
        b.add_box(0, h * 0.48, 0, w, 0.06, d, seat)
        b.add_box(0, h * 0.72, -d / 2 + 0.04, w, h * 0.5, 0.07, base)
        for sx in (-1, 1):
            for sz in (-1, 1):
                b.add_box(sx * (w / 2 - 0.04), h * 0.24, sz * (d / 2 - 0.04), 0.045, h * 0.48, 0.045, "#5c6672")
    elif cat == "tv":
        b.add_box(0, 0.02, 0, w * 0.5, 0.04, d * 0.7, "#3a4250")
        b.add_box(0, 0.12, 0, 0.1, 0.2, 0.06, "#3a4250")
        b.add_box(0, 0.2 + (h - 0.2) / 2, 0, w, h - 0.2, 0.06, base)
        b.add_box(0, 0.2 + (h - 0.2) / 2, 0.035, w - 0.08, h - 0.28, 0.01, "#4f86c6")
    elif cat == "ac":
        b.add_box(0, h / 2, 0, w, h, d, base)
        b.add_box(0, h * 0.2, d / 2 + 0.005, w * 0.86, h * 0.14, 0.02, "#98a4b0")
        b.add_box(w * 0.3, h * 0.72, d / 2 + 0.004, w * 0.16, h * 0.12, 0.012, "#3b4654")
    elif cat == "fridge":
        b.add_box(0, h / 2, 0, w, h, d, base)
        b.add_box(0, h * 0.62, d / 2 + 0.004, w - 0.04, 0.015, 0.012, "#8b97a4")
        b.add_box(w / 2 - 0.07, h * 0.78, d / 2 + 0.02, 0.025, h * 0.16, 0.03, "#6f7c8a")
        b.add_box(w / 2 - 0.07, h * 0.42, d / 2 + 0.02, 0.025, h * 0.22, 0.03, "#6f7c8a")
    elif cat == "lamp":
        b.add_cylinder(0, 0, 0, w * 0.32, 0.04, "#5c6672")
        b.add_cylinder(0, 0.04, 0, 0.025, h * 0.64, "#5c6672")
        b.add_cylinder(0, h * 0.64, 0, w * 0.42, h * 0.36, base, top_radius=w * 0.26)
    elif cat == "wardrobe":
        b.add_box(0, h / 2, 0, w, h, d, base)
        b.add_box(0, h / 2, d / 2 + 0.006, 0.02, h - 0.08, 0.012, "#6d5546")
        for sx in (-1, 1):
            b.add_box(sx * 0.06, h * 0.52, d / 2 + 0.03, 0.025, 0.22, 0.025, "#e6d3a3")
        b.add_box(0, 0.04, 0, w + 0.02, 0.08, d + 0.02, "#6d5546")
    elif cat == "sink":
        b.add_box(0, h * 0.36, 0, w, h * 0.72, d, "#8c7a68")
        b.add_box(0, h * 0.72 + 0.025, 0, w + 0.02, 0.05, d + 0.02, "#eceff2")
        b.add_box(0, h * 0.77, 0.02, w * 0.62, 0.03, d * 0.55, "#c7d0d8")
        b.add_cylinder(0, h * 0.75, -d / 2 + 0.1, 0.025, 0.16, "#aab3bd")
        b.add_box(0, h * 0.75 + 0.14, -d / 2 + 0.16, 0.05, 0.03, 0.14, "#aab3bd")
    elif cat == "toilet":
        b.add_box(0, h * 0.42, -d / 2 + 0.11, w * 0.92, h * 0.84, 0.18, base)
        b.add_cylinder(0, 0, 0.08, w * 0.4, h * 0.42, base, segments=18)
        b.add_box(0, h * 0.44, 0.08, w * 0.86, 0.05, d * 0.55, "#ffffff")
    elif cat == "shower":
        b.add_box(0, 0.04, 0, w, 0.08, d, "#dfe7ec")
        b.add_box(0, h / 2, -d / 2 + 0.015, w, h, 0.03, base)
        b.add_box(-w / 2 + 0.015, h / 2, 0, 0.03, h, d, base)
        b.add_cylinder(w * 0.25, h * 0.2, -d / 2 + 0.1, 0.025, h * 0.72, "#9aa5b1")
        b.add_box(w * 0.25, h * 0.95, -d / 2 + 0.24, 0.2, 0.04, 0.28, "#9aa5b1")
    elif cat == "counter":
        b.add_box(0, h * 0.45, 0, w, h * 0.9, d, base)
        b.add_box(0, h * 0.93, 0, w + 0.02, 0.06, d + 0.02, "#e9e4da")
        b.add_box(-w * 0.22, h * 0.5, d / 2 + 0.008, w * 0.36, 0.02, 0.012, "#8d7862")
        b.add_box(w * 0.22, h * 0.5, d / 2 + 0.008, w * 0.36, 0.02, 0.012, "#8d7862")
    elif cat == "nightstand":
        b.add_box(0, h / 2, 0, w, h, d, base)
        b.add_box(0, h * 0.68, d / 2 + 0.006, w - 0.06, 0.012, 0.012, "#6d5546")
        b.add_box(0, h * 0.34, d / 2 + 0.006, w - 0.06, 0.012, 0.012, "#6d5546")
        b.add_box(0, h * 0.68, d / 2 + 0.025, 0.05, 0.05, 0.03, "#e6d3a3")
        b.add_box(0, h * 0.34, d / 2 + 0.025, 0.05, 0.05, 0.03, "#e6d3a3")
    elif cat == "desk":
        b.add_box(0, h - 0.03, 0, w, 0.06, d, base)
        for sx in (-1, 1):
            b.add_box(sx * (w / 2 - 0.06), (h - 0.06) / 2, 0, 0.06, h - 0.06, d - 0.1, "#7a624d")
        b.add_box(w * 0.2, h * 0.62, 0, w * 0.42, h * 0.28, d * 0.5, "#8f7458")
    elif cat == "plant":
        b.add_cylinder(0, 0, 0, w * 0.3, h * 0.34, "#c97c5d", top_radius=w * 0.36)
        b.add_cylinder(0, h * 0.34, 0, 0.03, h * 0.4, "#5c7a4d")
        b.add_box(0, h * 0.64, 0, w * 0.8, h * 0.34, 0.06, base)
        b.add_box(0, h * 0.74, 0, 0.06, h * 0.42, d * 0.8, "#63b07c")
        b.add_box(0, h * 0.58, 0, w * 0.6, 0.06, d * 0.6, "#3f8859")
    elif cat == "washing_machine":
        b.add_box(0, h / 2, 0, w, h, d, base)
        b.add_box(0, h * 0.5, d / 2 + 0.006, w * 0.62, h * 0.5, 0.02, "#3e4b5b")
        b.add_box(0, h * 0.5, d / 2 + 0.02, w * 0.46, h * 0.36, 0.02, "#6d8fb0")
        b.add_box(0, h * 0.86, d / 2 + 0.008, w * 0.72, 0.05, 0.02, "#aab4bf")
    elif cat == "water_heater":
        b.add_cylinder(0, 0, 0, w * 0.45, h, base, segments=18)
        b.add_box(0, h * 0.18, d * 0.42, 0.08, 0.08, 0.05, "#5c6672")
    elif cat == "bookshelf":
        b.add_box(0, h / 2, 0, w, h, d, base)
        for i in range(1, 4):
            b.add_box(0, h * i / 4, d / 2 + 0.006, w - 0.06, 0.02, 0.012, "#6d5546")
        for i, c in enumerate(["#d9775f", "#5f8fd9", "#e0b85c", "#68b57f"]):
            b.add_box(-w * 0.3 + i * w * 0.2, h * 0.14, d / 2 + 0.005, w * 0.1, h * 0.2, 0.02, c)
    else:
        b.add_box(0, h / 2, 0, w, h, d, base)
        b.add_box(0, h - 0.015, 0, w + 0.01, 0.03, d + 0.01, "#7f8b98")
    return b


def furniture_glb(category: str, size: list[float] | tuple[float, float, float],
                  color: str | None = None) -> bytes:
    return build_furniture(category, size, color).to_glb()