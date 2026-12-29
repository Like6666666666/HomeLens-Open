"""PowerLens 采集内核配置（内嵌进 HomeLens 后，状态目录由 PowerService 指定到 HomeLens 数据目录）。"""
from __future__ import annotations

import os
import sys

# HomeLens 内嵌模式：状态目录覆盖（node.json / peers.json / energy.json 落到 <data>/powerlens/）
_STATE_DIR_OVERRIDE: str | None = None


def set_state_dir(path: str | None) -> None:
    global _STATE_DIR_OVERRIDE
    _STATE_DIR_OVERRIDE = str(path) if path else None

VERSION = "0.1.0"
APP_NAME = "PowerLens"

# 默认监听所有网卡，局域网内其他设备才能访问；只想本机使用请传 --host 127.0.0.1
DEFAULT_HOST = os.environ.get("POWERLENS_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.environ.get("POWERLENS_PORT", "8770"))
DEFAULT_INTERVAL = float(os.environ.get("POWERLENS_INTERVAL", "1.0"))
MIN_INTERVAL, MAX_INTERVAL = 0.5, 10.0
HISTORY_POINTS = int(os.environ.get("POWERLENS_HISTORY", "1800"))

# 局域网发现：UDP 信标端口；设为 POWERLENS_LAN=0 可整体关闭
LAN_PORT = int(os.environ.get("POWERLENS_LAN_PORT", "48770"))
LAN_ENABLED = os.environ.get("POWERLENS_LAN", "1").strip().lower() not in ("0", "false", "no", "off")

# 电价（元/kWh），用于把瓦时换算成电费
ELECTRICITY_PRICE = float(os.environ.get("POWERLENS_PRICE", "0.6"))

# TDP 覆盖：某些机型 TDP 无法可靠推断，允许手动指定
_tdp = os.environ.get("POWERLENS_TDP")
TDP_OVERRIDE = float(_tdp) if _tdp else None


def state_dir() -> str:
    if _STATE_DIR_OVERRIDE:
        os.makedirs(_STATE_DIR_OVERRIDE, exist_ok=True)
        return _STATE_DIR_OVERRIDE
    base = os.environ.get("POWERLENS_HOME")
    if base:
        return base
    if sys.platform.startswith("win"):
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        root = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        root = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(root, "PowerLens")


def web_dir() -> str:
    """打包后 web/ 与可执行文件同级，源码运行时在项目根目录。"""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "web"),
        os.path.join(here, "web"),
        os.path.join(os.path.dirname(here), "web"),
        os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "web"),
    ]
    for path in candidates:
        if path and os.path.isdir(path):
            return path
    return candidates[1]
