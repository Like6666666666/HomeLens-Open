"""HomeLens 核心数据模型：统一能力词汇表、设备、房间、物品。

设计原则：核心层不认识任何品牌。所有平台插件输出的设备都必须归一到这里的
Device / 能力词汇表；3D 场景里的 Item 先于设备存在，设备靠 binding 绑定到物品上。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any


class CapabilityError(ValueError):
    """能力值不合法（越界 / 枚举不符 / 只读能力被控制）。"""


# --------------------------------------------------------------------------- 能力词汇表
CAPABILITY_SPECS: dict[str, dict[str, Any]] = {
    "on_off": {"kind": "bool", "control": True, "label": "开关"},
    "brightness": {"kind": "int", "min": 0, "max": 100, "control": True, "label": "亮度"},
    "color_temp": {"kind": "int", "min": 2000, "max": 6500, "control": True, "label": "色温", "unit": "K"},
    "target_temp": {"kind": "float", "min": 5, "max": 35, "control": True, "label": "目标温度", "unit": "°C"},
    "hvac_mode": {
        "kind": "enum",
        "values": ["off", "cool", "heat", "auto", "dry", "fan"],
        "control": True,
        "label": "模式",
    },
    "fan_speed": {"kind": "enum", "values": ["auto", "low", "medium", "high"], "control": True, "label": "风速"},
    "swing": {"kind": "bool", "control": True, "label": "摆风"},
    "position": {"kind": "int", "min": 0, "max": 100, "control": True, "label": "开合度", "unit": "%"},
    "volume": {"kind": "int", "min": 0, "max": 100, "control": True, "label": "音量"},
    "lock": {"kind": "bool", "control": True, "label": "门锁"},
    "mode": {
        "kind": "enum",
        "values": ["auto", "manual", "cleaning", "docked", "eco", "sleep", "boost"],
        "control": True,
        "label": "模式",
    },
    # 只读遥测
    "power_w": {"kind": "float", "control": False, "label": "实时功率", "unit": "W"},
    "energy_kwh": {"kind": "float", "control": False, "label": "累计电量", "unit": "kWh"},
    "temperature": {"kind": "float", "control": False, "label": "温度", "unit": "°C"},
    "humidity": {"kind": "float", "control": False, "label": "湿度", "unit": "%"},
    "pm25": {"kind": "float", "control": False, "label": "PM2.5", "unit": "µg/m³"},
    "battery": {"kind": "int", "min": 0, "max": 100, "control": False, "label": "电量", "unit": "%"},
}

# 设备类别 -> 中文名
CATEGORY_LABELS: dict[str, str] = {
    "light": "灯光",
    "climate": "空调 / 温控",
    "curtain": "窗帘",
    "switch": "开关",
    "plug": "插座",
    "sensor": "传感器",
    "lock": "门锁",
    "purifier": "净化器",
    "appliance": "家电",
    "media": "影音",
    "vacuum": "扫地机",
    "computer": "电脑 / 节点",
    "gateway": "网关",
    "other": "其他",
}


def validate_value(capability: str, value: Any) -> Any:
    """校验并按能力定义归一化一个值，非法时抛 CapabilityError。"""
    spec = CAPABILITY_SPECS.get(capability)
    if spec is None:
        raise CapabilityError(f"未知能力: {capability}")
    if not spec["control"]:
        raise CapabilityError(f"能力 {capability} 是只读遥测，不能被控制")
    kind = spec["kind"]
    if kind == "bool":
        if not isinstance(value, bool):
            raise CapabilityError(f"{capability} 需要布尔值")
        return value
    if isinstance(value, bool):
        raise CapabilityError(f"{capability} 需要数字，不能是布尔值")
    if kind == "enum":
        if value not in spec["values"]:
            raise CapabilityError(f"{capability} 只能是 {spec['values']} 之一，收到 {value!r}")
        return value
    if kind in ("int", "float"):
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise CapabilityError(f"{capability} 需要数字，收到 {value!r}") from None
        if num != num or num in (float("inf"), float("-inf")):
            raise CapabilityError(f"{capability} 不是有限数字")
        if "min" in spec and num < spec["min"]:
            raise CapabilityError(f"{capability} 不能小于 {spec['min']}")
        if "max" in spec and num > spec["max"]:
            raise CapabilityError(f"{capability} 不能大于 {spec['max']}")
        if kind == "int":
            if int(num) != num:
                raise CapabilityError(f"{capability} 需要整数")
            return int(num)
        return round(num, 2)
    raise CapabilityError(f"未知能力类型: {kind}")


# --------------------------------------------------------------------------- 设备
@dataclass
class Device:
    id: str                      # "<platform>:<native_id>"
    platform: str
    native_id: str
    name: str
    category: str = "other"
    room: str | None = None
    manufacturer: str = ""
    model: str = ""
    capabilities: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    online: bool = True
    source: str = "cloud"        # local | cloud | bridge | virtual | mixed
    last_seen: float = field(default_factory=time.time)
    vendor_extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Device":
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def public_state(self) -> dict[str, Any]:
        """只暴露已声明能力对应的状态字段。"""
        return {k: v for k, v in self.state.items() if k in self.capabilities}


# --------------------------------------------------------------------------- 房间 / 物品
@dataclass
class Room:
    id: str
    name: str
    polygon: list[list[float]]   # [[x, z], ...] 单位米
    height: float = 2.7

    @property
    def area(self) -> float:
        pts = self.polygon
        if len(pts) < 3:
            return 0.0
        total = 0.0
        for i, (x1, z1) in enumerate(pts):
            x2, z2 = pts[(i + 1) % len(pts)]
            total += x1 * z2 - x2 * z1
        return round(abs(total) / 2.0, 2)

    @property
    def center(self) -> list[float]:
        pts = self.polygon
        if not pts:
            return [0.0, 0.0]
        return [round(sum(p[0] for p in pts) / len(pts), 2), round(sum(p[1] for p in pts) / len(pts), 2)]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "polygon": self.polygon, "height": self.height,
                "area": self.area, "center": self.center}


@dataclass
class Item:
    id: str
    room_id: str
    category: str
    label: str
    position: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])  # 世界坐标，米，y 为底部高度
    size: list[float] = field(default_factory=lambda: [0.5, 0.5, 0.5])      # [宽, 高, 深]
    rotation_y: float = 0.0       # 角度（度）
    mesh: str | None = None       # 相对资产包路径，如 objects/sofa_xxx.glb
    source: str = "generated"     # detected | generated | library | manual
    confidence: float | None = None
    bbox: list[float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _polygon_bbox(polygon: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in polygon]
    zs = [p[1] for p in polygon]
    return min(xs), min(zs), max(xs), max(zs)


def point_in_polygon(x: float, z: float, polygon: list[list[float]]) -> bool:
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, z1 = polygon[i]
        x2, z2 = polygon[(i + 1) % n]
        if (z1 > z) != (z2 > z):
            cross = (x2 - x1) * (z - z1) / (z2 - z1) + x1
            if x < cross:
                inside = not inside
    return inside


def room_for_point(rooms: list[Room], x: float, z: float) -> str | None:
    for room in rooms:
        if point_in_polygon(x, z, room.polygon):
            return room.id
    return None