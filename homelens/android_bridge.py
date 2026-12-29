"""Android APK 启动桥（Chaquopy 调用）。

APK 内的 MainActivity 通过 `Python.getModule("homelens.android_bridge").callAttr("start", dataDir)`
在进程内启动一个仅监听本机回环地址的 HomeLens 服务，随后用 WebView 加载 `http://127.0.0.1:<port>/`。
桌面端不会导入本模块，不影响原有 CLI / 测试。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

_server: Any = None
_thread: threading.Thread | None = None
BUNDLED_HOUSE_PATH = Path(__file__).resolve().parent / "assets" / "sample_house.zip"
BUNDLED_HOUSE_TAG = "sample-v1"


def ensure_bundled_house(data_dir: str | os.PathLike[str]) -> dict[str, Any] | None:
    """首次安装 / 从 0.3.x 升级时导入随 APK 打包的示例三居室户型（5 空间 / 23 物品）。

    通过 data/config.json 的 bundled_house 标记保证只自动导入一次；
    之后用户在 App 内导入或生成的其它户型不会被再次启动覆盖。
    桌面端不会调用本模块，不影响 CLI / 测试的空白起步。
    """
    if not BUNDLED_HOUSE_PATH.exists():
        return None
    try:
        from .core.store import Store
        from .twin3d.package import import_package_bytes

        store = Store(data_dir)
        cfg = store.load_config()
        marker = cfg.get("bundled_house") if isinstance(cfg.get("bundled_house"), dict) else {}
        if marker.get("tag") == BUNDLED_HOUSE_TAG and store.load_house() is not None:
            return None
        house = import_package_bytes(store, BUNDLED_HOUSE_PATH.read_bytes())
        cfg = store.load_config()
        cfg["bundled_house"] = {
            "tag": BUNDLED_HOUSE_TAG,
            "house_id": house.get("id"),
            "name": house.get("name"),
            "imported_at": time.time(),
        }
        store.save_config(cfg)
        return house
    except Exception:
        # 户型资源损坏或空间不足时仍允许 App 启动，用户可在「3D 生成」里手动导入 zip
        return None


def start(data_dir: str, host: str = "127.0.0.1", port: int = 0) -> int:
    """启动内嵌 HomeLens HTTP 服务（含 PowerLens），返回实际监听端口。可重复调用。"""
    global _server, _thread
    if _server is not None:
        return int(_server.server_address[1])
    data = Path(data_dir)
    data.mkdir(parents=True, exist_ok=True)
    os.environ["HOMELENS_DATA"] = str(data)
    # MainActivity 每 3 秒写入的电池 / 充电 / 亮屏状态（用于手机功耗总耗电与大肥鱼“玩手机”检测）
    os.environ["HOMELENS_ANDROID_ENV"] = str(data / "android_env.json")
    ensure_bundled_house(data)
    from .server import create_server

    srv = create_server(host, int(port), str(data), start_mock=False, auto_start=True, poll_interval=2.0)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.25}, name="homelens-http", daemon=True)
    t.start()
    _server, _thread = srv, t
    return int(srv.server_address[1])


def stop() -> None:
    """停止服务（Activity 退出/测试清理用）。"""
    global _server, _thread
    srv, _server = _server, None
    _thread = None
    if srv is not None:
        try:
            srv.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


def running() -> bool:
    return _server is not None and _thread is not None and _thread.is_alive()
