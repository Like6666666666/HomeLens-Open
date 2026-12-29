"""内置仿真平台（demo）：零配置即可体验全屋设备、控制与总功耗汇总。

它是真实适配器的一个「参考实现」：同样遵守 PlatformAdapter 接口，
没有任何特权；用户可以在接入中心把它关掉，进入「零平台接入」状态。
"""
from __future__ import annotations

import math
import threading
import time
from typing import Any

from ..core.models import Device, validate_value
from .base import AdapterContext, AdapterMeta, PlatformAdapter
from .registry import register


def _dev(native_id: str, name: str, category: str, room: str, manufacturer: str,
         capabilities: list[str], state: dict[str, Any], model: str = "", source: str = "virtual") -> Device:
    return Device(
        id=f"demo:{native_id}", platform="demo", native_id=native_id, name=name,
        category=category, room=room, manufacturer=manufacturer, model=model,
        capabilities=capabilities, state=state, online=True, source=source,
        last_seen=time.time(),
    )


def _initial_devices() -> dict[str, Device]:
    items = [
        _dev("living_light", "客厅主灯", "light", "客厅", "仿真照明", ["on_off", "brightness", "power_w"],
             {"on_off": True, "brightness": 75, "power_w": 24.0}, "L-100"),
        _dev("living_ac", "客厅空调", "climate", "客厅", "仿真环境", ["on_off", "target_temp", "hvac_mode", "fan_speed", "temperature", "power_w"],
             {"on_off": True, "hvac_mode": "cool", "target_temp": 26.0, "fan_speed": "auto", "temperature": 26.8, "power_w": 1080.0}, "AC-2P"),
        _dev("living_curtain", "客厅窗帘", "curtain", "客厅", "仿真窗饰", ["position"],
             {"position": 100}, "C-01"),
        _dev("living_tv", "客厅电视", "media", "客厅", "仿真影音", ["on_off", "volume", "power_w"],
             {"on_off": False, "volume": 22, "power_w": 0.0}, "TV-65"),
        _dev("living_sensor", "客厅温湿度计", "sensor", "客厅", "仿真传感", ["temperature", "humidity", "battery"],
             {"temperature": 25.6, "humidity": 52.0, "battery": 87}, "TH-01"),
        _dev("bed_light", "床头灯", "light", "主卧", "仿真照明", ["on_off", "brightness", "color_temp", "power_w"],
             {"on_off": False, "brightness": 40, "color_temp": 3000, "power_w": 0.0}, "L-200"),
        _dev("bed_ac", "主卧空调", "climate", "主卧", "仿真环境", ["on_off", "target_temp", "hvac_mode", "fan_speed", "temperature", "power_w"],
             {"on_off": False, "hvac_mode": "off", "target_temp": 25.0, "fan_speed": "low", "temperature": 26.2, "power_w": 0.0}, "AC-1.5P"),
        _dev("kitchen_plug", "厨房智能插座", "plug", "厨房", "仿真电工", ["on_off", "power_w", "energy_kwh"],
             {"on_off": True, "power_w": 820.0, "energy_kwh": 12.4}, "PLUG-16A"),
        _dev("fridge", "冰箱", "appliance", "厨房", "仿真家电", ["temperature", "mode", "power_w"],
             {"temperature": 4.0, "mode": "auto", "power_w": 65.0}, "FR-450"),
        _dev("door_lock", "入户门锁", "lock", "玄关", "仿真安防", ["lock", "battery"],
             {"lock": True, "battery": 92}, "LOCK-S1"),
        _dev("purifier", "空气净化器", "purifier", "次卧", "仿真环境", ["on_off", "fan_speed", "pm25", "power_w"],
             {"on_off": True, "fan_speed": "medium", "pm25": 18.0, "power_w": 32.0}, "AP-300"),
        _dev("robot", "扫地机器人", "vacuum", "客厅", "仿真清洁", ["on_off", "mode", "battery", "power_w"],
             {"on_off": False, "mode": "docked", "battery": 78, "power_w": 0.0}, "RV-1"),
    ]
    return {d.id: d for d in items}


def _recalc_power(dev: Device) -> None:
    """根据设备状态重算仿真功耗，供总功耗看板与 PowerLens 联动展示。"""
    cap = dev.capabilities
    if "power_w" not in cap:
        return
    nid = dev.native_id
    if nid == "living_light" or nid == "bed_light":
        on = bool(dev.state.get("on_off"))
        dev.state["power_w"] = round((2.0 + dev.state.get("brightness", 50) * 0.22), 1) if on else 0.0
    elif nid == "living_ac" or nid == "bed_ac":
        mode = dev.state.get("hvac_mode", "off")
        if mode == "off":
            dev.state["power_w"] = 0.0
        elif nid == "living_ac":
            dev.state["power_w"] = round(950 + abs(27.0 - float(dev.state.get("target_temp", 26))) * 80, 1)
        else:
            dev.state["power_w"] = round(700 + abs(27.0 - float(dev.state.get("target_temp", 25))) * 60, 1)
    elif nid == "living_tv":
        dev.state["power_w"] = 115.0 if dev.state.get("on_off") else 0.0
    elif nid == "kitchen_plug":
        dev.state["power_w"] = 820.0 if dev.state.get("on_off") else 0.0
    elif nid == "fridge":
        dev.state["power_w"] = 65.0
    elif nid == "purifier":
        if not dev.state.get("on_off"):
            dev.state["power_w"] = 0.0
        else:
            dev.state["power_w"] = {"low": 14.0, "medium": 32.0, "high": 52.0, "auto": 28.0}.get(dev.state.get("fan_speed", "auto"), 32.0)
    elif nid == "robot":
        dev.state["power_w"] = 45.0 if dev.state.get("on_off") else 0.0


@register
class DemoAdapter(PlatformAdapter):
    meta = AdapterMeta(
        id="demo",
        name="内置仿真家居",
        vendor="HomeLens",
        description="12 台虚拟设备（灯 / 空调 / 窗帘 / 插座 / 门锁 / 传感器等），零配置体验统一物模型、控制与总功耗汇总；可随时关闭进入零平台接入状态。",
        transport="virtual",
        categories=["light", "climate", "curtain", "plug", "sensor", "lock", "purifier", "appliance", "media", "vacuum"],
        notes="虚拟数据，不连接任何真实设备。",
    )

    def __init__(self, config: dict[str, Any] | None = None, ctx: AdapterContext | None = None) -> None:
        super().__init__(config, ctx)
        self._lock = threading.RLock()
        self._devices = _initial_devices()
        self._started_at = time.time()
        self._last_tick = time.time()
        self._started = False

    def start(self) -> None:
        with self._lock:
            self._started = True
            self._last_tick = time.time()

    def stop(self) -> None:
        with self._lock:
            self._started = False

    def status_detail(self) -> dict[str, Any]:
        return {"note": "仿真数据"}

    def poll(self) -> list[Device]:
        with self._lock:
            now = time.time()
            dt = max(0.0, now - self._last_tick)
            self._last_tick = now
            t = now - self._started_at
            sensor = self._devices["demo:living_sensor"]
            sensor.state["temperature"] = round(25.6 + 0.5 * math.sin(t / 40.0), 1)
            sensor.state["humidity"] = round(52.0 + 3.0 * math.sin(t / 55.0), 1)
            plug = self._devices["demo:kitchen_plug"]
            if plug.state.get("on_off") and dt < 60:
                plug.state["energy_kwh"] = round(float(plug.state.get("energy_kwh", 0.0)) + 820.0 * dt / 3_600_000.0, 4)
            for d in self._devices.values():
                d.last_seen = now
                d.online = True
            return [d for d in self._devices.values()]

    def execute(self, device: Device, capability: str, value: Any) -> dict[str, Any]:
        value = validate_value(capability, value)
        with self._lock:
            dev = self._devices.get(device.id)
            if dev is None:
                raise KeyError(f"未知设备 {device.id}")
            if capability not in dev.capabilities:
                raise ValueError(f"设备 {dev.name} 不支持能力 {capability}")
            dev.state[capability] = value
            # 让关联能力保持一致
            if capability == "on_off":
                if dev.category == "climate":
                    if value:
                        if dev.state.get("hvac_mode", "off") == "off":
                            dev.state["hvac_mode"] = "cool" if dev.state.get("target_temp", 26) <= 27 else "heat"
                    else:
                        dev.state["hvac_mode"] = "off"
                if dev.category == "vacuum":
                    dev.state["mode"] = "cleaning" if value else "docked"
            elif capability == "hvac_mode":
                dev.state["on_off"] = value != "off"
            elif capability == "mode" and dev.category == "vacuum":
                dev.state["on_off"] = value == "cleaning"
            _recalc_power(dev)
            dev.last_seen = time.time()
            return {k: dev.state[k] for k in dev.capabilities if k in dev.state}