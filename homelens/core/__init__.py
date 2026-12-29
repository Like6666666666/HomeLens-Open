from .models import (CAPABILITY_SPECS, CATEGORY_LABELS, CapabilityError, Device, Item, Room, validate_value)
from .store import Store
from .bus import EventBus

__all__ = [
    "CAPABILITY_SPECS", "CATEGORY_LABELS", "CapabilityError", "Device", "Item", "Room", "validate_value",
    "Store", "EventBus", "HomeCore", "PlatformNotFound", "DeviceNotFound", "AdapterExecutionError",
]

_MANAGER_NAMES = {"HomeCore", "PlatformNotFound", "DeviceNotFound", "AdapterExecutionError"}


def __getattr__(name):
    # 惰性导入 manager，避免 core <-> adapters 的循环导入
    if name in _MANAGER_NAMES:
        from . import manager
        return getattr(manager, name)
    raise AttributeError(name)
