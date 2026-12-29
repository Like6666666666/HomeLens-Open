"""内嵌版 PowerLens 采集内核（源自 PowerLens v0.1.0）：整机功耗 + CPU/内存/磁盘/网络/GPU/温度/进程 采样与局域网聚合。

只包含纯采集与聚合逻辑，HTTP 服务与前端面板由 HomeLens 的 server.py / web 统一承载。
依赖 psutil：缺失时由外层 PowerService 降级提示，不影响 HomeLens 其它模块。
"""
from .config import VERSION

__version__ = VERSION
__all__ = ["__version__"]
