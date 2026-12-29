"""Android APK 启动桥（Chaquopy 调用）。

APK 内的 MainActivity 通过 `Python.getModule("homelens.android_bridge").callAttr("start", dataDir)`
在进程内启动一个仅监听本机回环地址的 HomeLens 服务，随后用 WebView 加载 `http://127.0.0.1:<port>/`。
桌面端不会导入本模块，不影响原有 CLI / 测试。

v0.5.5：启动过程按阶段写入 data/boot_stage.txt（MainActivity 轮询显示在启动页），
便于真机定位卡在哪一步；Android 上内嵌 PowerLens 改为端口就绪后在后台线程启用，
psutil / 网卡枚举 / UDP 监听等初始化不再阻塞首屏。
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

_server: Any = None
_thread: threading.Thread | None = None
_STAGE_FILE: Path | None = None
_STAGE_LOCK = threading.Lock()
BUNDLED_HOUSE_PATH = Path(__file__).resolve().parent / "assets" / "sample_house.zip"
BUNDLED_HOUSE_TAG = "sample-v1"


def _stage(text: str) -> None:
    """把当前启动阶段写入 data/boot_stage.txt，供 MainActivity 显示（失败静默忽略）。"""
    path = _STAGE_FILE
    if path is None:
        return
    try:
        with _STAGE_LOCK:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - 诊断信息绝不能影响启动
        pass


def _is_android() -> bool:
    try:
        return bool(os.environ.get("ANDROID_ROOT") or os.environ.get("ANDROID_DATA")) or "android" in sys.platform.lower()
    except Exception:  # noqa: BLE001
        return False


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


def _late_powerlens(srv: Any, port: int, host: str) -> None:
    """端口就绪后，在后台线程启用内嵌 PowerLens（失败不影响主服务）。"""
    try:
        _stage("后台启用内嵌 PowerLens…")
        app = getattr(srv, "app", None)
        if app is None:
            return
        lan = os.environ.get("HOMELENS_POWERLENS_LAN", "1").strip().lower() not in ("0", "false", "no", "off")
        app.enable_powerlens(http_port=port, bind_host=host, interval=1.0, lan=lan)
        _stage("服务已就绪（PowerLens 已启用）")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        _stage("服务已就绪（PowerLens 启用失败，不影响使用）")


def start(data_dir: str, host: str = "127.0.0.1", port: int = 0,
          defer_powerlens: bool | None = None) -> int:
    """启动内嵌 HomeLens HTTP 服务（含 PowerLens），返回实际监听端口。可重复调用。"""
    global _server, _thread, _STAGE_FILE
    if _server is not None:
        return int(_server.server_address[1])
    data = Path(data_dir)
    data.mkdir(parents=True, exist_ok=True)
    _STAGE_FILE = data / "boot_stage.txt"
    if defer_powerlens is None:
        defer_powerlens = _is_android()
    # 标记当前进程由 Android 启动桥拉起：server_bind 跳过 getfqdn，preview 延迟导入 PIL（桌面端不受影响）
    os.environ["HOMELENS_ANDROID_BRIDGE"] = "1"
    _stage("准备数据目录…")
    os.environ["HOMELENS_DATA"] = str(data)
    # MainActivity 每 3 秒写入的电池 / 充电 / 亮屏状态（用于手机功耗总耗电与大肥鱼“玩手机”检测）
    os.environ["HOMELENS_ANDROID_ENV"] = str(data / "android_env.json")
    _stage("导入随包户型…")
    ensure_bundled_house(data)
    _stage("加载 HomeLens 服务模块…")
    from .server import create_server

    _stage("初始化核心服务…")
    srv = create_server(host, int(port), str(data), start_mock=False, auto_start=True, poll_interval=2.0,
                        start_powerlens=not defer_powerlens)
    actual_port = int(srv.server_address[1])
    _stage("启动 HTTP 服务…")
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.25}, name="homelens-http", daemon=True)
    t.start()
    _server, _thread = srv, t
    if defer_powerlens:
        threading.Thread(target=_late_powerlens, args=(srv, actual_port, host), daemon=True,
                         name="homelens-powerlens-late").start()
    _stage("服务已就绪，正在加载页面…")
    return actual_port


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