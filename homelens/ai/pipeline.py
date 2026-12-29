"""3D 户型生成管线：输入（示例 / 扫描 JSON / 走位视频）→ 外部 3D AI MCP → house_v1.zip。"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable

from ..core.bus import EventBus
from ..core.store import Store
from ..twin3d import preview as preview_mod
from ..twin3d import sample, schema
from ..twin3d.package import validate_zip_bytes
from .mcp_client import MCPError
from .providers import AI3DService, PROVIDER_SPECS

MAX_VIDEO_BYTES = 300 * 1024 * 1024
MAX_FRAMES = 8


def _now() -> float:
    return time.time()


class JobManager:
    def __init__(self, store: Store, ai: AI3DService, bus: EventBus | None = None) -> None:
        self.store = store
        self.ai = ai
        self.bus = bus
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._load_existing()

    def _load_existing(self) -> None:
        """启动时恢复磁盘上的历史任务；上次中断（queued/running）的任务标记为失败。"""
        loaded: list[dict[str, Any]] = []
        try:
            dirs = list(self.store.jobs_dir.glob("job-*"))
        except OSError:
            return
        for d in dirs:
            data = self.store.read_json(d / "job.json", default=None)
            if not isinstance(data, dict) or not data.get("id") or not data.get("kind"):
                continue
            if data.get("status") in ("queued", "running"):
                data.update(status="failed", step="failed", error="服务重启，任务已中断", message="失败：服务重启，任务已中断")
                self._persist(data)
            data.setdefault("logs", [])
            data.setdefault("result", None)
            data.setdefault("error", "")
            loaded.append(data)
        loaded.sort(key=lambda j: j.get("created_at") or 0)
        for job in loaded[-60:]:
            self._jobs[job["id"]] = job

    # ------------------------------------------------------------------ job store
    def _job_dir(self, job_id: str) -> Path:
        return self.store.jobs_dir / job_id

    def _persist(self, job: dict[str, Any]) -> None:
        try:
            self.store.write_json(self._job_dir(job["id"]) / "job.json", job)
        except OSError:
            pass

    def _update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            job.update(fields)
            job["updated_at"] = _now()
            snapshot = copy.deepcopy(job)
        self._persist(snapshot)
        if self.bus is not None:
            self.bus.publish("job_updated", {"job_id": job_id, "status": snapshot["status"], "progress": snapshot["progress"]})
        return snapshot

    def _log(self, job_id: str, text: str, level: str = "info") -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.setdefault("logs", []).append({"ts": _now(), "level": level, "text": text})
            if len(job["logs"]) > 120:
                job["logs"] = job["logs"][-120:]

    def _new_job(self, kind: str, provider: str, meta: dict[str, Any]) -> dict[str, Any]:
        if provider not in PROVIDER_SPECS:
            raise ValueError(f"未知的 3D 生成服务：{provider}")
        provider_pub = self.ai.get_provider(provider)
        if not provider_pub["enabled"]:
            raise ValueError(f"3D 生成服务「{provider_pub['name']}」未启用，请先到接入中心启用")
        job_id = "job-" + time.strftime("%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        now = _now()
        job: dict[str, Any] = {
            "id": job_id, "kind": kind, "provider": provider, "provider_name": provider_pub["name"],
            "status": "queued", "progress": 0, "step": "queued", "message": "已创建，等待开始",
            "logs": [], "error": "", "meta": meta, "result": None,
            "created_at": now, "updated_at": now,
        }
        self._job_dir(job_id).mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._jobs[job_id] = job
        self._persist(job)
        if self.bus is not None:
            self.bus.publish("job_updated", {"job_id": job_id, "status": "queued", "progress": 0})
        return copy.deepcopy(job)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job else None

    def public_job(self, job: dict[str, Any] | None) -> dict[str, Any] | None:
        if job is None:
            return None
        out = copy.deepcopy(job)
        res = out.get("result")
        if isinstance(res, dict):
            res.pop("zip_path", None)
            res["preview_url"] = f"/api/ai/jobs/{out['id']}/preview"
            res["package_url"] = f"/api/ai/jobs/{out['id']}/package"
            res["importable"] = out.get("status") == "done"
        return out

    def list_jobs(self, limit: int = 15) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j["created_at"], reverse=True)[:limit]
            return [self.public_job(copy.deepcopy(j)) for j in jobs]

    def get_zip_path(self, job_id: str) -> Path | None:
        job = self.get_job(job_id)
        if not job or job.get("status") != "done" or not job.get("result"):
            return None
        p = Path(job["result"]["zip_path"])
        return p if p.exists() else None

    def get_preview_path(self, job_id: str) -> Path | None:
        p = self._job_dir(job_id) / "preview.png"
        return p if p.exists() else None

    # ------------------------------------------------------------------ create jobs
    def create_demo_job(self, provider: str = "builtin", *, run_async: bool = True) -> dict[str, Any]:
        job = self._new_job("demo", provider, {"name": "示例三居室"})
        self._launch(job["id"], run_async)
        return self.public_job(self.get_job(job["id"]))  # type: ignore[return-value]

    def create_scan_job(self, payload: Any, provider: str = "builtin", *, run_async: bool = True) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("扫描 JSON 顶层必须是对象")
        name = str(payload.get("name") or "扫描导入户型")
        job = self._new_job("scan", provider, {"name": name, "filename": "scan.json"})
        self._job_dir(job["id"]).joinpath("scan.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self._launch(job["id"], run_async)
        return self.public_job(self.get_job(job["id"]))  # type: ignore[return-value]

    def create_video_job(self, video_bytes: bytes, filename: str, provider: str = "builtin", *,
                         name: str | None = None, run_async: bool = True) -> dict[str, Any]:
        if not video_bytes:
            raise ValueError("视频文件为空")
        if len(video_bytes) > MAX_VIDEO_BYTES:
            raise ValueError(f"视频过大（上限 {MAX_VIDEO_BYTES // (1024 * 1024)} MB）")
        safe_name = "".join(c for c in os.path.basename(filename or "walkthrough.mp4") if c.isalnum() or c in "._-") or "walkthrough.mp4"
        job = self._new_job("video", provider, {"name": name or os.path.splitext(safe_name)[0] or "视频识别户型", "filename": safe_name})
        self._job_dir(job["id"]).joinpath(safe_name).write_bytes(video_bytes)
        self._launch(job["id"], run_async)
        return self.public_job(self.get_job(job["id"]))  # type: ignore[return-value]

    def _launch(self, job_id: str, run_async: bool) -> None:
        if run_async:
            threading.Thread(target=self._run, args=(job_id,), name=f"job-{job_id}", daemon=True).start()
        else:
            self._run(job_id)

    def wait_for(self, job_id: str, timeout: float = 60.0) -> dict[str, Any] | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.get_job(job_id)
            if job and job["status"] in ("done", "failed"):
                return self.public_job(job)
            time.sleep(0.05)
        return self.public_job(self.get_job(job_id))

    # ------------------------------------------------------------------ execution
    def _run(self, job_id: str) -> None:
        job = self.get_job(job_id)
        if job is None:
            return
        try:
            self._update(job_id, status="running", progress=3, step="preparing", message="准备任务")
            self._log(job_id, f"开始任务：{job['kind']}，3D AI 服务：{job['provider_name']}")
            kind = job["kind"]
            if kind == "demo":
                self._run_demo(job_id, job)
            elif kind == "scan":
                self._run_scan(job_id, job)
            elif kind == "video":
                self._run_video(job_id, job)
            else:
                raise RuntimeError(f"未知任务类型：{kind}")
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) or exc.__class__.__name__
            self._log(job_id, f"任务失败：{msg}", "error")
            self._log(job_id, traceback.format_exc(limit=3), "debug")
            self._update(job_id, status="failed", step="failed", error=msg, message=f"失败：{msg}")

    # ---- kind: demo
    def _run_demo(self, job_id: str, job: dict[str, Any]) -> None:
        layout = sample.apartment_layout()
        items = self._normalize_items(layout["items"], log_id=job_id)
        self._generate_and_package(
            job_id, name=layout["name"], rooms=layout["rooms"], walls=layout["walls"], items=items,
            source="demo", extra_manifest={}, video_meta=None,
        )

    # ---- kind: scan
    def _run_scan(self, job_id: str, job: dict[str, Any]) -> None:
        self._update(job_id, step="probing", progress=8, message="校验扫描数据")
        scan_path = self._job_dir(job_id) / "scan.json"
        try:
            payload = json.loads(scan_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"扫描 JSON 无法读取：{exc}") from None
        norm = self._normalize_scan(job_id, payload, job["meta"].get("name") or "扫描导入户型")
        self._log(job_id, f"扫描数据：{len(norm['rooms'])} 个房间、{len(norm['objects'])} 件物品、{len(norm['walls'])} 段墙体")
        self._generate_and_package(
            job_id, name=norm["name"], rooms=norm["rooms"], walls=norm["walls"], items=norm["objects"],
            source="scan", extra_manifest={"scanner": payload.get("scanner", "")}, video_meta=None,
        )

    # ---- kind: video
    def _run_video(self, job_id: str, job: dict[str, Any]) -> None:
        job_dir = self._job_dir(job_id)
        filename = job["meta"].get("filename") or "walkthrough.mp4"
        video_path = job_dir / filename
        if not video_path.exists():
            raise RuntimeError("上传的视频文件不存在")
        self._update(job_id, step="probing", progress=8, message="分析视频信息")
        probe = self._probe_video(video_path)
        if probe:
            self._log(job_id, f"视频信息：{probe.get('width', '?')}×{probe.get('height', '?')}，时长 {probe.get('duration', '?')} 秒")
        self._update(job_id, step="extracting_frames", progress=16, message="抽取走位关键帧")
        frames_dir = job_dir / "frames"
        if frames_dir.exists():
            shutil.rmtree(frames_dir)
        frames = self._extract_frames(video_path, frames_dir)
        self._log(job_id, f"已用 ffmpeg 抽取 {len(frames)} 张关键帧：{', '.join(p.name for p in frames)}")
        self._update(job_id, step="analyzing", progress=32, message="调用 3D AI 服务理解户型与物品")
        analyzed = self.ai.analyze_walkthrough(
            job["provider"], [p.name for p in frames],
            name=job["meta"].get("name") or "视频识别户型", rooms_hint=5,
        )
        rooms = analyzed.get("rooms") or []
        walls = analyzed.get("walls") or []
        objects = analyzed.get("objects") or []
        if not rooms or not isinstance(objects, list):
            raise RuntimeError("视频理解结果缺少 rooms / objects")
        recognition = analyzed.get("recognition") or {}
        self._log(job_id, f"识别结果：{len(rooms)} 个房间、{len(objects)} 件物品（provider={recognition.get('provider')}，mode={recognition.get('mode', 'mcp')}）")
        if recognition.get("mode") == "demo":
            self._log(job_id, "提示：当前为演示识别器返回的示例布局；接入真实视频理解 / 3D 重建 MCP 后可返回真实户型", "warn")
        if not walls:
            walls = self._outer_walls(rooms)
            self._log(job_id, "识别结果未包含墙体，已按房间外接矩形生成外墙", "warn")
        items = self._normalize_items(objects, log_id=job_id)
        extra = {"recognition": recognition,
                 "video": {"filename": filename, "frames": len(frames), **probe}}
        self._generate_and_package(
            job_id, name=str(analyzed.get("name") or job["meta"].get("name")), rooms=rooms, walls=walls, items=items,
            source="video", extra_manifest=extra, video_meta={"frames": len(frames)},
        )

    # ------------------------------------------------------------------ helpers
    def _normalize_items(self, raw_items: list[Any], log_id: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for i, it in enumerate(raw_items or []):
            if not isinstance(it, dict):
                continue
            iid = str(it.get("id") or f"item_{i + 1}")
            base = iid
            n = 1
            while iid in seen:
                n += 1
                iid = f"{base}_{n}"
            seen.add(iid)
            pos = it.get("position") if isinstance(it.get("position"), list) else [0, 0, 0]
            if len(pos) == 2:
                pos = [pos[0], 0, pos[1]]
            size = it.get("size") if isinstance(it.get("size"), list) else [0.6, 0.6, 0.6]
            item = {
                "id": iid,
                "room_id": str(it.get("room_id") or ""),
                "category": str(it.get("category") or "default"),
                "label": str(it.get("label") or it.get("category") or "物品"),
                "position": [float(x) for x in pos[:3]] if len(pos) >= 3 else [0, 0, 0],
                "size": [float(x) for x in size[:3]] if len(size) >= 3 else [0.6, 0.6, 0.6],
                "rotation_y": float(it.get("rotation_y") or 0.0),
                "source": str(it.get("source") or ("detected" if it.get("confidence") is not None else "generated")),
                "confidence": it.get("confidence"),
            }
            out.append(item)
        return out

    def _normalize_scan(self, job_id: str, payload: Any, default_name: str) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise RuntimeError("扫描 JSON 顶层必须是对象")
        raw_rooms = payload.get("rooms")
        if not isinstance(raw_rooms, list) or not raw_rooms:
            raise RuntimeError("扫描 JSON 缺少 rooms 数组")
        rooms: list[dict[str, Any]] = []
        for i, r in enumerate(raw_rooms):
            if not isinstance(r, dict):
                raise RuntimeError(f"rooms[{i}] 必须是对象")
            rid = str(r.get("id") or f"room_{i + 1}")
            rooms.append({
                "id": rid,
                "name": str(r.get("name") or f"房间 {i + 1}"),
                "polygon": r.get("polygon"),
                "height": float(r.get("height") or 2.7),
            })
        walls = payload.get("walls")
        if not isinstance(walls, list) or not walls:
            walls = self._outer_walls(rooms)
            self._log(job_id, "扫描数据未包含墙体，已按房间外接矩形生成外墙（无内墙/门窗）", "warn")
        raw_objects = payload.get("objects")
        if raw_objects is None:
            raw_objects = []
        if not isinstance(raw_objects, list):
            raise RuntimeError("扫描 JSON 的 objects 必须是数组")
        room_ids = {r["id"] for r in rooms}
        items: list[dict[str, Any]] = []
        for i, o in enumerate(raw_objects):
            if not isinstance(o, dict):
                raise RuntimeError(f"objects[{i}] 必须是对象")
            o = dict(o)
            o.setdefault("id", f"obj_{i + 1}")
            if o.get("room_id") not in room_ids:
                raise RuntimeError(f"objects[{i}].room_id 引用了不存在的房间：{o.get('room_id')!r}")
            o.setdefault("source", "detected" if o.get("confidence") is not None else "manual")
            if o.get("source") == "detected" and o.get("confidence") is None:
                o["confidence"] = 0.9
            items.append(o)
        norm_items = self._normalize_items(items, log_id=job_id)
        return {"name": str(payload.get("name") or default_name), "rooms": rooms, "walls": walls, "objects": norm_items}

    @staticmethod
    def _outer_walls(rooms: list[dict[str, Any]]) -> list[dict[str, Any]]:
        xs: list[float] = []
        zs: list[float] = []
        for r in rooms:
            for p in r.get("polygon") or []:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    xs.append(float(p[0]))
                    zs.append(float(p[1]))
        if not xs:
            return []
        x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
        h = max([float(r.get("height") or 2.7) for r in rooms] or [2.7])
        pad = 0.1
        x0, x1, z0, z1 = x0 - pad, x1 + pad, z0 - pad, z1 + pad
        t = 0.2
        return [
            {"id": "outer_n", "start": [x0, z0], "end": [x1, z0], "thickness": t, "height": h, "openings": []},
            {"id": "outer_e", "start": [x1, z0], "end": [x1, z1], "thickness": t, "height": h, "openings": []},
            {"id": "outer_s", "start": [x1, z1], "end": [x0, z1], "thickness": t, "height": h, "openings": []},
            {"id": "outer_w", "start": [x0, z1], "end": [x0, z0], "thickness": t, "height": h, "openings": []},
        ]

    def _generate_and_package(self, job_id: str, *, name: str, rooms: list[dict[str, Any]], walls: list[dict[str, Any]],
                              items: list[dict[str, Any]], source: str, extra_manifest: dict[str, Any],
                              video_meta: dict[str, Any] | None) -> None:
        job = self.get_job(job_id)
        assert job is not None
        provider = job["provider"]
        total = len(items)
        self._update(job_id, step="generating_objects", progress=20, message=f"生成 {total} 件物品的 3D 模型")
        self._log(job_id, f"开始生成 {total} 件物品模型（服务：{job['provider_name']}）")
        if provider == "builtin":
            generator = {"provider": "builtin", "tool": "builtin.furniture", "mode": "procedural", "job_id": job_id}
        else:
            cfg = self.ai._entry(provider).get("config", {})
            generator = {"provider": provider, "tool": cfg.get("tool") or "generate_object", "mode": "mcp", "job_id": job_id,
                         "endpoint": cfg.get("endpoint", "")}
        done_count = 0
        mcp_meta: dict[str, Any] = {"triangles": 0, "views_used": 0}

        def object_builder(item: dict[str, Any], out_path: Path) -> None:
            nonlocal done_count
            try:
                data, meta = self.ai.generate_object_bytes(provider, item)
            except MCPError as exc:
                raise RuntimeError(f"物品「{item['label']}」通过 {job['provider_name']} 生成失败：{exc}") from None
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"物品「{item['label']}」生成失败：{exc}") from None
            out_path.write_bytes(data)
            done_count += 1
            if isinstance(meta.get("triangles"), int):
                mcp_meta["triangles"] += meta["triangles"]
            if meta.get("views_used"):
                mcp_meta["views_used"] += int(meta["views_used"])
            pct = 20 + int(55 * done_count / max(1, total))
            self._update(job_id, progress=min(pct, 75), message=f"生成物品模型 {done_count}/{total}：{item['label']}")
            if done_count == total or done_count % 5 == 0:
                self._log(job_id, f"模型生成进度 {done_count}/{total}（最近：{item['label']}）")

        work = self._job_dir(job_id) / "pkg"
        if work.exists():
            shutil.rmtree(work)
        out_zip = self._job_dir(job_id) / "house_v1.zip"
        self._update(job_id, step="packaging", progress=78, message="打包 house_v1 资产包")
        extra = dict(extra_manifest)
        if provider != "builtin":
            generator["stats"] = mcp_meta
        try:
            sample.build_package_from_parts(
                work, out_zip, name=name, rooms=rooms, walls=walls, items=items, source=source,
                generator=generator, object_builder=object_builder, extra_manifest=extra,
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self._update(job_id, step="validating", progress=90, message="按 house_v1 规范校验资产包")
        data_bytes = out_zip.read_bytes()
        try:
            parsed = validate_zip_bytes(data_bytes)
        except schema.PackageError as exc:
            raise RuntimeError(f"生成的资产包未通过 house_v1 校验：{exc}") from None
        prev = parsed["files"].get("preview.png")
        if prev:
            (self._job_dir(job_id) / "preview.png").write_bytes(prev)
        rooms_clean = parsed["rooms"]
        items_clean = parsed["items"]
        area = sum(_poly_area(r["polygon"]) for r in rooms_clean)
        result = {
            "zip_path": str(out_zip),
            "name": parsed["manifest"]["name"],
            "source": source,
            "rooms": len(rooms_clean),
            "items": len(items_clean),
            "area_m2": round(area, 1),
            "size_bytes": len(data_bytes),
            "generator": generator,
            "recognition": parsed["manifest"].get("recognition"),
            "video": parsed["manifest"].get("video"),
        }
        self._log(job_id, f"校验通过：{result['rooms']} 个房间、{result['items']} 件物品、{result['area_m2']} m²、{len(data_bytes) // 1024} KB")
        self._update(job_id, status="done", progress=100, step="done", message="3D 户型包已生成，可导入全屋", result=result, error="")

    # ------------------------------------------------------------------ video helpers
    @staticmethod
    def _probe_video(path: Path) -> dict[str, Any]:
        out: dict[str, Any] = {}
        try:
            proc = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height,codec_name",
                 "-of", "json", str(path)], capture_output=True, text=True, timeout=20,
            )
            if proc.returncode == 0:
                info = json.loads(proc.stdout or "{}")
                dur = float((info.get("format") or {}).get("duration") or 0)
                out["duration"] = round(dur, 1)
                for st in info.get("streams") or []:
                    if st.get("width") and st.get("height"):
                        out["width"], out["height"] = st["width"], st["height"]
                        out["codec"] = st.get("codec_name", "")
                        break
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return out

    @staticmethod
    def _extract_frames(video_path: Path, frames_dir: Path) -> list[Path]:
        frames_dir.mkdir(parents=True, exist_ok=True)
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("未找到 ffmpeg，无法从视频抽帧；请安装 ffmpeg，或改用扫描 JSON / 示例户型")
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video_path),
               "-vf", "fps=1/2,scale=480:-2", "-frames:v", str(MAX_FRAMES), str(frames_dir / "frame_%02d.jpg")]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            raise RuntimeError("视频抽帧超时（>120 秒）") from None
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip().splitlines()[-2:]
            raise RuntimeError("视频抽帧失败：" + (" / ".join(tail) if tail else f"ffmpeg 退出码 {proc.returncode}"))
        frames = sorted(frames_dir.glob("frame_*.jpg"))
        if not frames:
            raise RuntimeError("未能从视频中抽到关键帧（视频可能损坏、过短或格式不受支持）")
        return frames


def _poly_area(poly: list[list[float]]) -> float:
    total = 0.0
    for i, (x1, z1) in enumerate(poly):
        x2, z2 = poly[(i + 1) % len(poly)]
        total += x1 * z2 - x2 * z1
    return abs(total) / 2.0