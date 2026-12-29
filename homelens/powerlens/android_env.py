"""Android 运行时环境桥（电池 / 充电 / 亮屏状态）。

APK 的 MainActivity 每 3 秒把 `BatteryManager` + `PowerManager.isInteractive()`
写入应用私有目录下的 `android_env.json`，并通过环境变量 `HOMELENS_ANDROID_ENV`
告诉内嵌 PowerLens 该文件位置。Python 侧只读该 JSON，不依赖 Android API。

桌面端没有该环境变量，函数直接返回 None，不影响任何既有行为。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

ENV_PATH_ENV = "HOMELENS_ANDROID_ENV"
DEFAULT_MAX_AGE = 180.0


def env_path() -> str:
    return os.environ.get(ENV_PATH_ENV, "").strip()


def read_env(max_age: float = DEFAULT_MAX_AGE) -> dict[str, Any] | None:
    """读取 MainActivity 写入的 Android 运行时快照；过期或损坏返回 None。"""
    path = env_path()
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    updated = data.get("updated_at")
    if isinstance(updated, (int, float)) and updated > 0 and max_age > 0:
        if time.time() - float(updated) > max_age:
            return None
    return data


def battery_from_env(env: dict[str, Any] | None) -> dict[str, Any] | None:
    """把 android_env 归一成 PowerLens 的 battery 字段（可与 sysfs 结果合并）。"""
    if not isinstance(env, dict):
        return None
    percent = env.get("battery_percent")
    if not isinstance(percent, (int, float)) or percent < 0:
        return None
    percent = round(max(0.0, min(100.0, float(percent))), 1)
    charging = bool(env.get("charging"))
    if charging and percent >= 99.5:
        state = "Full"
    elif charging:
        state = "Charging"
    else:
        state = "Discharging"
    return {
        "percent": percent,
        "state": state,
        "plugged": charging,
        "charging": charging,
        "screen_on": bool(env.get("screen_on")),
        "temp_c": env.get("temp_c") if isinstance(env.get("temp_c"), (int, float)) else None,
        "source": "android_env",
        "available": True,
    }