"""本地持久化：配置、户型资产目录、上传与任务目录。全部 JSON 原子写入。"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class Store:
    def __init__(self, data_dir: str | os.PathLike[str]) -> None:
        self.root = Path(data_dir).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.houses_dir = self.root / "houses"
        self.jobs_dir = self.root / "jobs"
        self.samples_dir = self.root / "samples"
        self.uploads_dir = self.root / "uploads"
        for d in (self.houses_dir, self.jobs_dir, self.samples_dir, self.uploads_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.config_path = self.root / "config.json"
        self.current_path = self.root / "current_house.json"
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ JSON
    def read_json(self, path: Path, default: Any = None) -> Any:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            return default

    def write_json(self, path: Path, data: Any) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        _atomic_write(path, payload)

    # ------------------------------------------------------------------ config
    def load_config(self) -> dict[str, Any]:
        with self._lock:
            cfg = self.read_json(self.config_path, default=None)
        if not isinstance(cfg, dict):
            cfg = {}
        cfg.setdefault("platforms", {})
        cfg.setdefault("ai_providers", {})
        return cfg

    def save_config(self, cfg: dict[str, Any]) -> None:
        with self._lock:
            self.write_json(self.config_path, cfg)

    # ------------------------------------------------------------------ house
    def current_house_id(self) -> str | None:
        meta = self.read_json(self.current_path, default=None)
        if isinstance(meta, dict):
            hid = meta.get("house_id")
            if hid and (self.houses_dir / hid / "house.json").exists():
                return hid
        return None

    def set_current_house(self, house_id: str | None) -> None:
        if house_id is None:
            try:
                self.current_path.unlink()
            except FileNotFoundError:
                pass
            return
        self.write_json(self.current_path, {"house_id": house_id})

    def house_dir(self, house_id: str) -> Path:
        return self.houses_dir / house_id

    def load_house(self, house_id: str | None = None) -> dict[str, Any] | None:
        hid = house_id or self.current_house_id()
        if not hid:
            return None
        return self.read_json(self.houses_dir / hid / "house.json", default=None)

    def save_house(self, house: dict[str, Any]) -> None:
        self.write_json(self.houses_dir / house["id"] / "house.json", house)

    def new_house_id(self) -> str:
        return "house-" + time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()

    def copy_tree_atomic(self, src: Path, dst: Path) -> None:
        """把已校验的临时目录替换为目标目录。"""
        dst.parent.mkdir(parents=True, exist_ok=True)
        backup = dst.with_name(dst.name + ".old-" + os.urandom(2).hex())
        if dst.exists():
            os.replace(dst, backup)
        os.replace(src, dst)
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)

    def new_job_dir(self, job_id: str) -> Path:
        d = self.jobs_dir / job_id
        d.mkdir(parents=True, exist_ok=True)
        return d