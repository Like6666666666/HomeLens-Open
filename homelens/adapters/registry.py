"""适配器注册表：新增平台只需写一个模块并 @register。"""
from __future__ import annotations

from typing import Any, Type

from .base import PlatformAdapter

_REGISTRY: dict[str, Type[PlatformAdapter]] = {}


def register(cls: Type[PlatformAdapter]) -> Type[PlatformAdapter]:
    _REGISTRY[cls.meta.id] = cls
    return cls


def get(platform_id: str) -> Type[PlatformAdapter] | None:
    return _REGISTRY.get(platform_id)


def all_ids() -> list[str]:
    return list(_REGISTRY.keys())


def all_metas() -> list[dict[str, Any]]:
    return [cls.meta.to_dict() for cls in _REGISTRY.values()]


def ensure_builtin_loaded() -> None:
    """导入内置适配器模块以触发注册。"""
    from . import demo, ha, haier, powerlens  # noqa: F401