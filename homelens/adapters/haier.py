"""海尔智家开放平台（海极网）OAuth 第三方应用适配器脚手架。

官方通道：企业开发者在海极网注册 → 创建智能应用获得 systemId/systemKey →
通过 OAuth 2.0 账号授权访问用户自己的海尔设备。
本模块实现了完整的授权码流程、令牌刷新、设备归一化与控制调用；设备/控制接口的
路径与字段可在配置项中调整，以匹配审核通过后应用实际获得的 API 文档。
"""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

from ..core.models import Device, validate_value
from ._http import HttpConnectionError, HttpError, request_json
from .base import AdapterContext, AdapterMeta, ConfigField, PlatformAdapter
from .registry import register

_CATEGORY_MAP = {
    "ac": "climate", "air_conditioner": "climate", "airconditioner": "climate", "climate": "climate",
    "fridge": "appliance", "refrigerator": "appliance", "washer": "appliance", "oven": "appliance",
    "water_heater": "appliance", "appliance": "appliance",
    "light": "light", "lamp": "light",
    "curtain": "curtain", "cover": "curtain",
    "sensor": "sensor",
    "plug": "plug", "socket": "plug",
    "lock": "lock",
    "purifier": "purifier", "fan": "purifier",
    "switch": "switch",
}

_STATUS_KEY_MAP = {
    "on": "on_off", "on_off": "on_off", "onoff": "on_off", "power": "on_off", "switch": "on_off", "switch_status": "on_off",
    "brightness": "brightness", "bright": "brightness",
    "temp": "target_temp", "target_temp": "target_temp", "target_temperature": "target_temp", "settemperature": "target_temp", "set_temperature": "target_temp",
    "current_temp": "temperature", "current_temperature": "temperature", "indoor_temp": "temperature", "indoor_temperature": "temperature", "temperature": "temperature",
    "humidity": "humidity",
    "mode": "hvac_mode", "hvac_mode": "hvac_mode", "work_mode": "hvac_mode",
    "fan_speed": "fan_speed", "windspeed": "fan_speed", "fan_speed_level": "fan_speed",
    "position": "position", "curtain_position": "position",
    "volume": "volume",
    "lock": "lock", "lock_status": "lock",
    "pm25": "pm25",
    "battery": "battery",
    "power_w": "power_w", "power_consumption": "power_w",
    "energy_kwh": "energy_kwh", "energy": "energy_kwh",
}

_CATEGORY_DEFAULT_CAPS = {
    "climate": ["on_off", "hvac_mode", "target_temp", "temperature"],
    "light": ["on_off", "brightness"],
    "switch": ["on_off"],
    "plug": ["on_off"],
    "curtain": ["position"],
    "lock": ["lock"],
    "purifier": ["on_off", "fan_speed"],
}

_HVAC_VALUES = {"off", "cool", "heat", "auto", "dry", "fan"}


def _to_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() in ("1", "true", "on", "open", "yes", "locked")


def _to_num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@register
class HaierAdapter(PlatformAdapter):
    meta = AdapterMeta(
        id="haier",
        name="海尔智家开放平台（海极网）",
        vendor="海尔",
        description="通过海尔智家开放平台 OAuth 2.0 账号授权接入海尔设备。需要企业开发者资质并在海极网创建智能应用获取 systemId / systemKey；授权后设备出现在统一物模型中。",
        transport="cloud",
        requires_credentials=True,
        supports_oauth=True,
        config_fields=[
            ConfigField("client_id", "systemId（云应用 ID）", "text", required=True, placeholder="海极网创建智能应用后获得"),
            ConfigField("client_secret", "systemKey（云应用密钥）", "password", required=True, secret=True, placeholder="海极网创建智能应用后获得"),
            ConfigField("auth_url", "OAuth 授权地址", "url", required=True,
                        placeholder="https://account.haier.com/oauth/authorize",
                        help="海极网 OAuth 授权登录页地址（以应用审核文档为准）"),
            ConfigField("token_url", "OAuth 令牌地址", "url", required=True,
                        placeholder="https://account.haier.com/oauth/token"),
            ConfigField("api_base", "开放 API 基地址", "url", required=True,
                        placeholder="https://api.haier.com/open/v1"),
            ConfigField("devices_path", "设备列表路径", "text", placeholder="/devices"),
            ConfigField("control_path", "控制路径模板", "text", placeholder="/devices/{id}/commands",
                        help="用 {id} 代表设备 ID；POST {capability, value}"),
            ConfigField("scope", "授权范围 scope", "text", placeholder="openid"),
            ConfigField("redirect_uri", "回调地址 redirect_uri", "text",
                        placeholder="留空则自动使用 本服务地址 + /api/oauth/haier/callback",
                        help="需与海极网应用配置的回调地址一致"),
            ConfigField("access_token", "access_token（授权后自动写入）", "password", secret=True),
            ConfigField("refresh_token", "refresh_token（授权后自动写入）", "password", secret=True),
        ],
        categories=["climate", "appliance", "light", "curtain", "plug", "lock", "purifier", "sensor"],
        docs_url="https://www.haigeek.com/haigeekWeb/",
        notes="设备列表/控制接口路径与字段需按审核通过后应用实际获得的文档在配置中调整；未获企业资质前可先用 Home Assistant 桥接。",
    )

    def __init__(self, config: dict[str, Any] | None = None, ctx: AdapterContext | None = None) -> None:
        super().__init__(config, ctx)
        self._token_refreshed_at: float | None = None

    # ------------------------------------------------------------------ helpers
    def _api_base(self) -> str:
        return str(self.config.get("api_base") or "").strip().rstrip("/")

    def _redirect_uri(self, fallback: str = "") -> str:
        return str(self.config.get("redirect_uri") or "").strip() or fallback

    def _validate_base(self) -> None:
        for key in ("client_id", "client_secret", "auth_url", "token_url", "api_base"):
            if not str(self.config.get(key) or "").strip():
                raise ValueError(f"缺少必填配置：{key}")

    def authorize_url(self, redirect_uri: str, state: str) -> str | None:
        self._validate_base()
        params = {
            "client_id": self.config["client_id"],
            "response_type": "code",
            "redirect_uri": self._redirect_uri(redirect_uri),
            "state": state,
        }
        if self.config.get("scope"):
            params["scope"] = self.config["scope"]
        sep = "&" if "?" in self.config["auth_url"] else "?"
        return f"{self.config['auth_url']}{sep}{urlencode(params)}"

    def _store_tokens(self, token_payload: dict[str, Any]) -> None:
        if not isinstance(token_payload, dict) or not token_payload.get("access_token"):
            raise ValueError("令牌响应中没有 access_token")
        expires_in = _to_num(token_payload.get("expires_in")) or 3600.0
        updates = {
            "access_token": token_payload["access_token"],
            "refresh_token": token_payload.get("refresh_token") or self.config.get("refresh_token", ""),
            "expires_at": time.time() + expires_in,
        }
        self.config.update(updates)
        self._token_refreshed_at = time.time()
        if self.ctx is not None:
            self.ctx.save_config(self.meta.id, updates)

    def handle_oauth_callback(self, query: dict[str, list[str]], redirect_uri: str) -> dict[str, Any]:
        if query.get("error"):
            raise ValueError(f"授权被拒绝：{query.get('error_description', query['error'])}")
        code = (query.get("code") or [""])[0]
        if not code:
            raise ValueError("回调缺少 code 参数")
        self._validate_base()
        payload = request_json(
            "POST",
            self.config["token_url"],
            form={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": self.config["client_id"],
                "client_secret": self.config["client_secret"],
                "redirect_uri": self._redirect_uri(redirect_uri),
            },
            timeout=12,
        )
        if not isinstance(payload, dict):
            raise ValueError("令牌接口返回格式异常")
        self._store_tokens(payload)
        return {"ok": True, "expires_in": payload.get("expires_in"), "scope": payload.get("scope", "")}

    def _refresh(self) -> bool:
        refresh_token = str(self.config.get("refresh_token") or "").strip()
        if not refresh_token:
            return False
        try:
            payload = request_json(
                "POST",
                self.config["token_url"],
                form={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": self.config["client_id"],
                    "client_secret": self.config["client_secret"],
                },
                timeout=12,
            )
            self._store_tokens(payload)
            return True
        except (HttpError, HttpConnectionError, ValueError):
            return False

    def _ensure_token(self, force_refresh: bool = False) -> str:
        token = str(self.config.get("access_token") or "").strip()
        expires_at = _to_num(self.config.get("expires_at")) or 0.0
        if force_refresh or not token or (expires_at and time.time() > expires_at - 60):
            if self._refresh():
                token = str(self.config.get("access_token") or "").strip()
        if not token:
            raise ValueError("尚未完成海尔账号授权（请点击「去授权」）")
        return token

    def _api(self, method: str, path: str, *, json_body: Any = None) -> Any:
        url = self._api_base() + path
        for attempt in range(2):
            token = self._ensure_token(force_refresh=(attempt == 1))
            try:
                return request_json(method, url, headers={"Authorization": f"Bearer {token}"}, json_body=json_body, timeout=10)
            except HttpError as exc:
                if exc.status == 401 and attempt == 0 and self.config.get("refresh_token"):
                    continue
                raise
        raise RuntimeError("unreachable")

    # ------------------------------------------------------------------ mapping
    def _map_device(self, raw: dict[str, Any]) -> Device | None:
        if not isinstance(raw, dict):
            return None
        native_id = str(raw.get("id") or raw.get("deviceId") or raw.get("device_id") or raw.get("mac") or "").strip()
        if not native_id:
            return None
        name = str(raw.get("name") or raw.get("deviceName") or raw.get("device_name") or native_id)
        raw_cat = str(raw.get("category") or raw.get("type") or raw.get("deviceType") or "").strip().lower()
        category = _CATEGORY_MAP.get(raw_cat, "other")
        status = raw.get("status") or raw.get("state") or raw.get("properties") or {}
        if not isinstance(status, dict):
            status = {}
        # 兼容：状态字段与设备元数据平铺在同一层
        flat = {k: v for k, v in raw.items() if k not in ("status", "state", "properties")}
        merged = {**flat, **status}
        state: dict[str, Any] = {}
        for k, v in merged.items():
            mapped = _STATUS_KEY_MAP.get(str(k).lower())
            if not mapped:
                continue
            if mapped == "on_off":
                state[mapped] = _to_bool(v)
            elif mapped in ("temperature", "target_temp", "power_w", "energy_kwh", "humidity", "pm25"):
                num = _to_num(v)
                if num is not None:
                    state[mapped] = round(num, 2)
            elif mapped == "hvac_mode":
                m = str(v).lower()
                state[mapped] = m if m in _HVAC_VALUES else "auto"
            elif mapped in ("brightness", "position", "volume", "battery"):
                num = _to_num(v)
                if num is not None:
                    state[mapped] = int(round(num))
            elif mapped == "fan_speed":
                fs = str(v).lower()
                state[mapped] = fs if fs in ("auto", "low", "medium", "high") else "auto"
            elif mapped == "lock":
                state[mapped] = _to_bool(v)
        caps = [c for c in _CATEGORY_DEFAULT_CAPS.get(category, []) if c not in state]
        caps = list(state.keys()) + caps
        # 固定能力顺序：控制能力在前，遥测在后
        ordered = [c for c in ["on_off", "brightness", "hvac_mode", "target_temp", "fan_speed", "position", "volume", "lock", "mode"]
                   if c in caps]
        ordered += [c for c in caps if c not in ordered]
        return Device(
            id=f"haier:{native_id}",
            platform="haier",
            native_id=native_id,
            name=name,
            category=category,
            room=raw.get("room") or raw.get("roomName") or None,
            manufacturer=str(raw.get("brand") or "海尔"),
            model=str(raw.get("model") or raw.get("productModel") or ""),
            capabilities=ordered,
            state={k: v for k, v in state.items() if k in ordered},
            online=bool(raw.get("online", True)),
            source="cloud",
            last_seen=time.time(),
            vendor_extras={"raw_category": raw_cat},
        )

    def poll(self) -> list[Device]:
        payload = self._api("GET", str(self.config.get("devices_path") or "/devices"))
        items: Any = payload
        if isinstance(payload, dict):
            for key in ("devices", "list", "items", "data"):
                if isinstance(payload.get(key), list):
                    items = payload[key]
                    break
                if isinstance(payload.get(key), dict):
                    inner = payload[key]
                    for k2 in ("devices", "list", "items"):
                        if isinstance(inner.get(k2), list):
                            items = inner[k2]
                            break
                    else:
                        continue
                    break
        if isinstance(items, dict):
            items = items.get("devices") or items.get("list") or items.get("items") or []
        if not isinstance(items, list):
            raise RuntimeError("海尔设备列表返回格式异常")
        out = []
        for raw in items:
            dev = self._map_device(raw)
            if dev:
                out.append(dev)
        return out

    def execute(self, device: Device, capability: str, value: Any) -> dict[str, Any]:
        value = validate_value(capability, value)
        path = str(self.config.get("control_path") or "/devices/{id}/commands").format(id=device.native_id)
        self._api("POST", path, json_body={"capability": capability, "value": value})
        patch: dict[str, Any] = {capability: value}
        if capability == "on_off" and device.category == "climate":
            if value and device.state.get("hvac_mode", "off") == "off":
                patch["hvac_mode"] = "cool"
            if not value:
                patch["hvac_mode"] = "off"
        if capability == "hvac_mode":
            patch["on_off"] = value != "off"
        return patch

    def test(self) -> tuple[bool, str]:
        try:
            self._validate_base()
            if not self.config.get("access_token"):
                return False, "凭据已填写，但尚未完成海尔账号授权，请点击「去授权」"
            devices = self.poll()
            return True, f"授权有效，读取到 {len(devices)} 台海尔设备"
        except HttpError as exc:
            if exc.status in (401, 403):
                return False, "授权已失效或无权限，请重新授权"
            return False, f"海极网接口返回错误：{exc}"
        except (HttpConnectionError, ValueError, RuntimeError) as exc:
            return False, str(exc)