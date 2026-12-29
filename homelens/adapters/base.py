"""平台适配器 SDK：所有智能家居平台插件实现这里的 PlatformAdapter。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any

from ..core.models import Device


@dataclass
class ConfigField:
    key: str
    label: str
    type: str = "text"            # text | password | url | number | bool | select | textarea
    required: bool = False
    placeholder: str = ""
    help: str = ""
    options: list[dict[str, str]] | None = None   # select: [{"value": "...", "label": "..."}]
    secret: bool = False


@dataclass
class AdapterMeta:
    id: str
    name: str
    vendor: str
    description: str
    transport: str                # virtual | bridge | cloud | local
    config_fields: list[ConfigField] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    requires_credentials: bool = False
    supports_oauth: bool = False
    docs_url: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["transport_label"] = {
            "virtual": "虚拟仿真",
            "bridge": "桥接（HA / MQTT）",
            "cloud": "官方云 API",
            "local": "局域网本地",
        }.get(self.transport, self.transport)
        return d


class AdapterContext:
    """适配器可用的最小上下文（不暴露核心内部实现）。"""

    def __init__(self, data_dir: str, persist: Any = None, services: dict[str, Any] | None = None) -> None:
        self.data_dir = data_dir
        # persist(platform_id, config_updates)：把 OAuth token 等回写配置（由 Manager 注入）
        self._persist = persist
        # services：宿主注入的可选进程内服务（例如 "power" → 内嵌 PowerLens 的 PowerService）
        self.services: dict[str, Any] = dict(services or {})

    def save_config(self, platform_id: str, updates: dict[str, Any]) -> None:
        if self._persist is not None:
            self._persist(platform_id, updates)


class PlatformAdapter:
    """平台适配器基类。

    生命周期：start() -> 周期性 poll() -> execute() / stop()。
    一个适配器失败绝不影响其他适配器；Manager 负责隔离与状态缓存。
    """

    meta: AdapterMeta

    def __init__(self, config: dict[str, Any] | None = None, ctx: AdapterContext | None = None) -> None:
        self.config: dict[str, Any] = dict(config or {})
        self.ctx = ctx

    # ---- lifecycle
    def start(self) -> None:  # noqa: B027 - 可选钩子
        return None

    def stop(self) -> None:  # noqa: B027
        return None

    def poll(self) -> list[Device]:
        return []

    def execute(self, device: Device, capability: str, value: Any) -> dict[str, Any]:
        """下发控制，返回需要合并进 device.state 的状态增量。"""
        raise NotImplementedError(f"{self.meta.id} 不支持控制 {capability}")

    # ---- diagnostics
    def test(self) -> tuple[bool, str]:
        """连接自检。默认实现：启动 + 拉一次设备 + 停止。"""
        try:
            self.start()
            devices = self.poll()
            return True, f"连接成功，发现 {len(devices)} 个设备"
        except Exception as exc:  # noqa: BLE001
            return False, f"连接失败：{exc}"
        finally:
            try:
                self.stop()
            except Exception:  # noqa: BLE001
                pass

    def status_detail(self) -> dict[str, Any]:
        return {}

    # ---- OAuth（可选）
    def authorize_url(self, redirect_uri: str, state: str) -> str | None:
        return None

    def handle_oauth_callback(self, query: dict[str, list[str]], redirect_uri: str) -> dict[str, Any]:
        raise NotImplementedError

    @classmethod
    def default_config(cls) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in cls.meta.config_fields:
            if f.type == "bool":
                out[f.key] = False
            elif f.type == "number":
                out[f.key] = 0
            else:
                out[f.key] = ""
        return out