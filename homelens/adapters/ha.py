"""Home Assistant 桥接适配器。

用 Home Assistant 作为「万能网关」：一个适配器即可覆盖 HA 背后的米家（官方
Xiaomi Home 集成）、格力（官方 gree 本地集成）、海尔、Matter 以及上千品牌。
本适配器只把 HA 当成受用户授权的本地服务来调用，不搬运任何第三方集成代码。
"""
from __future__ import annotations

import time
from typing import Any

from ..core.models import Device, validate_value
from ._http import HttpConnectionError, HttpError, request_json
from .base import AdapterContext, AdapterMeta, ConfigField, PlatformAdapter
from .registry import register

DEFAULT_DOMAINS = "light,climate,switch,sensor,cover,lock,fan,media_player,vacuum"

_HA_HVAC_TO_OURS = {"heat_cool": "auto"}
_OURS_HVAC_TO_HA = {"auto": "heat_cool"}
_HVAC_VALUES = ["off", "cool", "heat", "auto", "dry", "fan"]


def _map_hvac(mode: str | None) -> str:
    if not mode:
        return "off"
    mode = str(mode)
    mapped = _HA_HVAC_TO_OURS.get(mode, mode)
    return mapped if mapped in _HVAC_VALUES else "auto"


def _num(v: Any, default: float | None = None) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


@register
class HomeAssistantAdapter(PlatformAdapter):
    meta = AdapterMeta(
        id="ha",
        name="Home Assistant 桥接",
        vendor="Home Assistant（开源）",
        description="把 Home Assistant 当作统一网关：一个适配器接入 HA 背后的米家、格力、海尔、Matter 等设备。需要 HA 地址与长期访问令牌（Long-Lived Access Token）。",
        transport="bridge",
        requires_credentials=True,
        config_fields=[
            ConfigField("base_url", "HA 地址", "url", required=True, placeholder="http://homeassistant.local:8123",
                        help="例如 http://192.168.1.10:8123（不带结尾斜杠）"),
            ConfigField("token", "长期访问令牌", "password", required=True, secret=True,
                        placeholder="在 HA 个人资料 → 安全 → 长期访问令牌 中创建", help="仅保存在本机 data 目录，不会上传"),
            ConfigField("include_domains", "接入的实体域", "text", placeholder=DEFAULT_DOMAINS,
                        help="逗号分隔；默认 light,climate,switch,sensor,cover,lock,fan,media_player,vacuum"),
            ConfigField("exclude_entities", "排除的实体", "text", placeholder="sensor.cpu_temperature, light.kitchen_strip",
                        help="逗号分隔的 entity_id，优先级高于 include_domains"),
        ],
        categories=["light", "climate", "switch", "sensor", "curtain", "lock", "purifier", "media", "vacuum"],
        docs_url="https://www.home-assistant.io/integrations/gree/",
        notes="米家官方 HA 集成许可证仅限非商业用于 Home Assistant；我们只通过 HA 的公开 REST API 做客户端。",
    )

    def __init__(self, config: dict[str, Any] | None = None, ctx: AdapterContext | None = None) -> None:
        super().__init__(config, ctx)
        self.base_url = str(self.config.get("base_url") or "").strip().rstrip("/")
        self.token = str(self.config.get("token") or "").strip()
        self.include_domains = {
            d.strip() for d in str(self.config.get("include_domains") or DEFAULT_DOMAINS).split(",") if d.strip()
        }
        self.exclude_entities = {
            e.strip() for e in str(self.config.get("exclude_entities") or "").split(",") if e.strip()
        }
        self._entity_cache: dict[str, dict[str, Any]] = {}
        self._last_entities: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ HTTP
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _validate_config(self) -> None:
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("HA 地址需要以 http:// 或 https:// 开头")
        if not self.token:
            raise ValueError("缺少长期访问令牌")

    def test(self) -> tuple[bool, str]:
        try:
            self._validate_config()
            body = request_json("GET", self._url("/api/"), headers=self._headers(), timeout=8)
            if isinstance(body, str) and "API running" in body:
                states = request_json("GET", self._url("/api/states"), headers=self._headers(), timeout=8)
                count = len(states) if isinstance(states, list) else 0
                return True, f"已连接 Home Assistant，读取到 {count} 个实体"
            return False, f"非预期的响应：{str(body)[:80]}"
        except HttpError as exc:
            if exc.status == 401:
                return False, "令牌无效（401），请检查长期访问令牌"
            return False, f"HA 返回错误：{exc}"
        except (HttpConnectionError, ValueError) as exc:
            return False, str(exc)

    # ------------------------------------------------------------------ mapping
    def _map_entity(self, ent: dict[str, Any]) -> Device | None:
        entity_id = ent.get("entity_id") or ""
        if "." not in entity_id:
            return None
        domain, object_id = entity_id.split(".", 1)
        if domain not in self.include_domains or entity_id in self.exclude_entities:
            return None
        attrs = ent.get("attributes") or {}
        raw_state = str(ent.get("state", "unknown"))
        online = raw_state not in ("unavailable", "unknown")
        name = str(attrs.get("friendly_name") or object_id.replace("_", " ").title())
        room = attrs.get("area_name") or None
        state: dict[str, Any] = {}
        caps: list[str] = []
        category = "other"

        if domain == "light":
            category = "light"
            caps = ["on_off", "brightness"]
            state["on_off"] = raw_state == "on"
            if attrs.get("brightness") is not None:
                state["brightness"] = int(round(_num(attrs.get("brightness"), 0) / 255 * 100))
            else:
                state["brightness"] = 100 if raw_state == "on" else 0
        elif domain == "climate":
            category = "climate"
            ha_modes = attrs.get("hvac_modes") or ["off", "cool", "heat", "auto"]
            mapped_modes: list[str] = []
            for m in ha_modes:
                mm = _map_hvac(m)
                if mm not in mapped_modes:
                    mapped_modes.append(mm)
            if not mapped_modes:
                mapped_modes = ["off"]
            caps = ["hvac_mode", "target_temp", "temperature"]
            state["hvac_mode"] = _map_hvac(raw_state)
            if attrs.get("temperature") is not None:
                state["target_temp"] = _num(attrs.get("temperature"), 26.0)
            if attrs.get("current_temperature") is not None:
                state["temperature"] = _num(attrs.get("current_temperature"))
            state["on_off"] = raw_state != "off"
            # 只保留该实体真实支持的模式，供 UI 下拉使用
            self._entity_cache[entity_id] = {"ha_modes": ha_modes, "mapped_modes": mapped_modes}
        elif domain in ("switch", "input_boolean"):
            category = "switch"
            caps = ["on_off"]
            state["on_off"] = raw_state == "on"
        elif domain == "sensor":
            unit = str(attrs.get("unit_of_measurement") or "")
            dc = str(attrs.get("device_class") or "")
            val = _num(raw_state)
            if dc == "temperature" or unit in ("°C", "℃"):
                caps = ["temperature"]
                state["temperature"] = val
                category = "sensor"
            elif dc == "humidity" or unit == "%" and dc == "humidity":
                caps = ["humidity"]
                state["humidity"] = val
                category = "sensor"
            elif dc == "pm25" or "µg/m³" in unit or "μg/m³" in unit:
                caps = ["pm25"]
                state["pm25"] = val
                category = "sensor"
            elif dc == "power" or unit in ("W", "kW"):
                caps = ["power_w"]
                state["power_w"] = val * 1000 if unit == "kW" and val is not None else val
                category = "sensor"
            elif dc == "energy" or unit in ("kWh", "Wh"):
                caps = ["energy_kwh"]
                state["energy_kwh"] = val / 1000 if unit == "Wh" and val is not None else val
                category = "sensor"
            elif dc == "battery" or unit == "%":
                caps = ["battery"]
                state["battery"] = int(val) if val is not None else None
                category = "sensor"
            else:
                return None
        elif domain == "cover":
            category = "curtain"
            caps = ["position"]
            if attrs.get("current_position") is not None:
                state["position"] = int(_num(attrs.get("current_position"), 0))
            else:
                state["position"] = 100 if raw_state == "open" else 0
        elif domain == "lock":
            category = "lock"
            caps = ["lock"]
            state["lock"] = raw_state == "locked"
        elif domain == "fan":
            category = "purifier"
            caps = ["on_off", "fan_speed"]
            state["on_off"] = raw_state == "on"
            pct = _num(attrs.get("percentage"))
            if pct is None:
                state["fan_speed"] = "auto"
            elif pct <= 33:
                state["fan_speed"] = "low"
            elif pct <= 66:
                state["fan_speed"] = "medium"
            else:
                state["fan_speed"] = "high"
        elif domain == "media_player":
            category = "media"
            caps = ["on_off", "volume"]
            state["on_off"] = raw_state not in ("off", "standby", "unavailable")
            vol = _num(attrs.get("volume_level"))
            state["volume"] = int(round(vol * 100)) if vol is not None else 0
        elif domain == "vacuum":
            category = "vacuum"
            caps = ["on_off", "mode"]
            state["on_off"] = raw_state == "cleaning"
            state["mode"] = "cleaning" if raw_state == "cleaning" else "docked"
        else:
            return None

        return Device(
            id=f"ha:{entity_id}",
            platform="ha",
            native_id=entity_id,
            name=name,
            category=category,
            room=room,
            manufacturer="Home Assistant",
            model=entity_id.split(".", 1)[0],
            capabilities=caps,
            state=state,
            online=online,
            source="bridge",
            last_seen=time.time(),
            vendor_extras={"entity_id": entity_id, "domain": domain, "raw_state": raw_state,
                           "area_name": room, "mapped_hvac_modes": self._entity_cache.get(entity_id, {}).get("mapped_modes")},
        )

    def poll(self) -> list[Device]:
        self._validate_config()
        entities = request_json("GET", self._url("/api/states"), headers=self._headers(), timeout=8)
        if not isinstance(entities, list):
            raise RuntimeError("HA /api/states 返回格式异常")
        self._last_entities = entities
        devices: list[Device] = []
        for ent in entities:
            if not isinstance(ent, dict):
                continue
            dev = self._map_entity(ent)
            if dev is not None:
                devices.append(dev)
        return devices

    # ------------------------------------------------------------------ control
    def _call_service(self, domain: str, service: str, data: dict[str, Any]) -> None:
        request_json("POST", self._url(f"/api/services/{domain}/{service}"), headers=self._headers(), json_body=data, timeout=8)

    def execute(self, device: Device, capability: str, value: Any) -> dict[str, Any]:
        value = validate_value(capability, value)
        entity_id = device.native_id
        domain = entity_id.split(".", 1)[0]
        patch: dict[str, Any] = {capability: value}

        if domain == "light":
            if capability == "on_off":
                self._call_service("light", "turn_on" if value else "turn_off", {"entity_id": entity_id})
            elif capability == "brightness":
                self._call_service("light", "turn_on", {"entity_id": entity_id, "brightness": int(round(value * 255 / 100))})
                patch["on_off"] = value > 0
            else:
                raise ValueError(f"light 不支持能力 {capability}")
        elif domain == "climate":
            if capability == "hvac_mode":
                ha_mode = _OURS_HVAC_TO_HA.get(value, value)
                self._call_service("climate", "set_hvac_mode", {"entity_id": entity_id, "hvac_mode": ha_mode})
                patch["on_off"] = value != "off"
            elif capability == "target_temp":
                self._call_service("climate", "set_temperature", {"entity_id": entity_id, "temperature": value})
            else:
                raise ValueError(f"climate 不支持能力 {capability}")
        elif domain in ("switch", "input_boolean"):
            if capability != "on_off":
                raise ValueError(f"switch 不支持能力 {capability}")
            self._call_service(domain, "turn_on" if value else "turn_off", {"entity_id": entity_id})
        elif domain == "cover":
            if capability != "position":
                raise ValueError(f"cover 不支持能力 {capability}")
            self._call_service("cover", "set_cover_position", {"entity_id": entity_id, "position": value})
        elif domain == "lock":
            if capability != "lock":
                raise ValueError(f"lock 不支持能力 {capability}")
            self._call_service("lock", "lock" if value else "unlock", {"entity_id": entity_id})
        elif domain == "fan":
            if capability == "on_off":
                self._call_service("fan", "turn_on" if value else "turn_off", {"entity_id": entity_id})
            elif capability == "fan_speed":
                pct = {"low": 33, "medium": 66, "high": 100, "auto": 50}[value]
                self._call_service("fan", "set_percentage", {"entity_id": entity_id, "percentage": pct})
                patch["on_off"] = True
            else:
                raise ValueError(f"fan 不支持能力 {capability}")
        elif domain == "media_player":
            if capability == "on_off":
                self._call_service("media_player", "turn_on" if value else "turn_off", {"entity_id": entity_id})
            elif capability == "volume":
                self._call_service("media_player", "volume_set", {"entity_id": entity_id, "volume_level": round(value / 100, 3)})
            else:
                raise ValueError(f"media_player 不支持能力 {capability}")
        elif domain == "vacuum":
            if capability == "on_off":
                self._call_service("vacuum", "start" if value else "return_to_base", {"entity_id": entity_id})
                patch["mode"] = "cleaning" if value else "docked"
            elif capability == "mode":
                if value == "cleaning":
                    self._call_service("vacuum", "start", {"entity_id": entity_id})
                    patch["on_off"] = True
                else:
                    self._call_service("vacuum", "return_to_base", {"entity_id": entity_id})
                    patch["on_off"] = False
            else:
                raise ValueError(f"vacuum 不支持能力 {capability}")
        else:
            raise ValueError(f"该实体类型不支持控制：{domain}")
        return patch