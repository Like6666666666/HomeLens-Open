"""DeepSeek 大肥鱼状态机：把家中设备 / 电脑 / 手机 / 夜深 / 手表睡眠信号映射成 3D 角色状态。

状态来源全部是可解释的：
  watch_sleep  手表睡眠信号（当前由 /api/fish/signal 提供，后续鸿蒙手表直接上报）
  sweeping     扫地机器人开启 / 清扫中（来自 HomeCore 设备状态）
  steam        本机 Steam 客户端或 Steam 游戏进程（psutil 进程名，5 秒缓存）
  phone        手机节点亮屏使用中（PowerLens cluster 里的 Android / HarmonyOS / iOS 节点）
  sleep_tip    夜深人静窗口（默认 23:00–06:00，可被环境变量覆盖）
  idle         以上都没有时的待命状态

优先级：watch_sleep > sweeping > steam > phone > sleep_tip > idle。
用户也可以在 3D 面板里手动选择场景（演示 / 预览），不会影响真实检测结果。
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from typing import Any, Callable

PHONE_PLATFORMS = ("android", "harmonyos", "ios")
WATCH_SLEEP_TTL = 14 * 3600.0

SCENARIOS: list[dict[str, str]] = [
    {"id": "auto", "emoji": "✨", "label": "自动检测", "hint": "按扫地机 / Steam / 手机 / 时间自动切换"},
    {"id": "sweeping", "emoji": "🧹", "label": "在扫地", "hint": "大肥鱼在扫地机旁扫地"},
    {"id": "phone", "emoji": "📱", "label": "玩手机", "hint": "大肥鱼窝在沙发上刷手机"},
    {"id": "steam", "emoji": "🎮", "label": "Steam 游戏", "hint": "大肥鱼在台式机前打 Steam 游戏"},
    {"id": "sleep_tip", "emoji": "🌙", "label": "夜深提示", "hint": "夜深人静，该睡觉了"},
    {"id": "watch_sleep", "emoji": "💤", "label": "手表睡眠", "hint": "鸿蒙手表监测入睡 → 穿睡衣在床上睡觉"},
]
SCENARIO_IDS = tuple(s["id"] for s in SCENARIOS)

MODE_META: dict[str, dict[str, str]] = {
    "idle": {
        "emoji": "🐟", "title": "大肥鱼在客厅摸鱼",
        "summary": "家里很安静，DeepSeek 大肥鱼在客厅待命，等待设备点亮新状态。",
    },
    "sweeping": {
        "emoji": "🧹", "title": "大肥鱼在扫地",
        "summary": "检测到扫地机器人开启清扫，大肥鱼正在扫地机旁边帮忙扫地。",
    },
    "phone": {
        "emoji": "📱", "title": "大肥鱼在玩手机",
        "summary": "检测到手机正在使用，大肥鱼窝在沙发上刷手机。",
    },
    "steam": {
        "emoji": "🎮", "title": "大肥鱼在玩 Steam 电脑游戏",
        "summary": "检测到台式机正在运行 Steam / 游戏进程，大肥鱼在电脑桌前打 Steam 游戏。",
    },
    "sleep_tip": {
        "emoji": "🌙", "title": "夜深人静，该睡觉了",
        "summary": "已经夜深啦，大肥鱼提醒你放下手机早点休息 💤",
    },
    "watch_sleep": {
        "emoji": "💤", "title": "大肥鱼穿睡衣睡觉中",
        "summary": "手表监测到已入睡，大肥鱼换上睡衣、躺在床上睡觉 💤",
    },
}

STEAM_CLIENT_HINTS = (
    "steam", "steamwebhelper", "steamservice", "gameoverlayui",
    "steamerrorreporter", "steamlaunch",
)
STEAM_GAME_NAMES = {
    "cs2", "dota2", "pubg", "eldenring", "cyberpunk2077", "gta5", "r5", "destiny2",
    "apex_legends", "stardew valley", "hollow_knight", "bg3", "baldur's gate 3",
    "forzahorizon5", "witcher3", "sekiro", "blackmythwukong", "b1-win64-shipping",
    "monsterhunterrise", "l4d2", "left4dead2", "tf2", "portal2", "terraria",
    "rimworld", "factorio", "valheim", "vrising", "palworld",
}


def _parse_hhmm(value: str, default: tuple[int, int]) -> tuple[int, int]:
    try:
        parts = str(value).strip().split(":")
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except (ValueError, IndexError):
        pass
    return default


def _fmt_hhmm(hm: tuple[int, int]) -> str:
    return f"{hm[0]:02d}:{hm[1]:02d}"


def detect_steam_processes() -> dict[str, Any]:
    """扫描本机进程名，判断是否在运行 Steam 或 Steam 游戏（只读、失败静默）。"""
    try:
        import psutil
    except Exception:  # noqa: BLE001
        return {"available": False, "active": False, "processes": []}
    matched: set[str] = set()
    try:
        for proc in psutil.process_iter(["name"]):
            try:
                raw = (proc.info.get("name") or "").strip().lower()
            except (psutil.Error, KeyError, AttributeError):
                continue
            if not raw:
                continue
            name = raw[:-4] if raw.endswith(".exe") else raw
            if any(h in name for h in STEAM_CLIENT_HINTS) or name in STEAM_GAME_NAMES:
                # 避免把本应用/测试脚本自身误判：要求名称本身像 Steam 或命中游戏
                if "homelens" not in name:
                    matched.add(raw)
    except Exception:  # noqa: BLE001
        pass
    procs = sorted(matched)[:8]
    return {"available": True, "active": bool(procs), "processes": procs}


class FishStateService:
    def __init__(self, core, power=None, store=None, *,
                 now_fn: Callable[[], float] | None = None,
                 steam_detector: Callable[[], dict[str, Any]] | None = None,
                 bedtime: tuple[str, str] | None = None) -> None:
        self.core = core
        self.power = power
        self.store = store
        self._now = now_fn or time.time
        self._steam_detector = steam_detector or detect_steam_processes
        self._steam_cache: tuple[float, dict[str, Any]] = (0.0, {"available": False, "active": False, "processes": []})
        if bedtime is None:
            bedtime = (
                os.environ.get("HOMELENS_BEDTIME_START", "23:00"),
                os.environ.get("HOMELENS_BEDTIME_END", "06:00"),
            )
        self._bed_start = _parse_hhmm(bedtime[0], (23, 0))
        self._bed_end = _parse_hhmm(bedtime[1], (6, 0))
        self._lock = threading.RLock()
        self._scenario = "auto"
        self._watch: dict[str, Any] | None = None
        self._load()

    # ------------------------------------------------------------------ 持久化
    def _load(self) -> None:
        if self.store is None:
            return
        try:
            cfg = self.store.load_config()
        except Exception:  # noqa: BLE001
            return
        fish = cfg.get("fish") if isinstance(cfg.get("fish"), dict) else {}
        scenario = str(fish.get("scenario") or "auto")
        if scenario in SCENARIO_IDS:
            self._scenario = scenario
        watch = fish.get("watch_signal")
        if isinstance(watch, dict) and watch.get("sleeping"):
            ts = watch.get("ts")
            if isinstance(ts, (int, float)) and 0 <= self._now() - float(ts) <= WATCH_SLEEP_TTL:
                self._watch = watch

    def _save(self) -> None:
        if self.store is None:
            return
        try:
            cfg = self.store.load_config()
            payload: dict[str, Any] = {"scenario": self._scenario}
            if self._watch:
                payload["watch_signal"] = self._watch
            cfg["fish"] = payload
            self.store.save_config(cfg)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 控制
    def set_scenario(self, scenario: Any) -> dict[str, Any]:
        sid = str(scenario or "auto").strip().lower()
        if sid not in SCENARIO_IDS:
            raise ValueError(f"未知大肥鱼场景：{scenario!r}（可选：{', '.join(SCENARIO_IDS)}）")
        with self._lock:
            self._scenario = sid
            self._save()
        return self.state()

    def set_watch_signal(self, payload: dict[str, Any] | None) -> dict[str, Any]:
        """接收睡眠信号（未来鸿蒙手表调用）：{sleeping: bool, source, ts}。"""
        body = payload if isinstance(payload, dict) else {}
        sleeping = bool(body.get("sleeping"))
        now = self._now()
        with self._lock:
            if sleeping:
                ts = body.get("ts")
                ts = float(ts) if isinstance(ts, (int, float)) and ts > 0 else now
                self._watch = {
                    "sleeping": True,
                    "source": str(body.get("source") or "harmony_watch")[:40],
                    "ts": ts,
                    "since": float(body.get("since")) if isinstance(body.get("since"), (int, float)) else ts,
                }
            else:
                self._watch = None
            self._save()
        return self.state()

    # ------------------------------------------------------------------ 检测
    def _bedtime_info(self, now: float) -> dict[str, Any]:
        local = datetime.fromtimestamp(now)
        hhmm = local.hour * 60 + local.minute
        s = self._bed_start[0] * 60 + self._bed_start[1]
        e = self._bed_end[0] * 60 + self._bed_end[1]
        if s == e:
            in_window = False
        elif s > e:
            in_window = hhmm >= s or hhmm < e
        else:
            in_window = s <= hhmm < e
        return {
            "start": _fmt_hhmm(self._bed_start),
            "end": _fmt_hhmm(self._bed_end),
            "in_window": bool(in_window),
            "local_time": local.strftime("%H:%M"),
        }

    def _detect_sweeping(self) -> dict[str, Any]:
        try:
            payload = self.core.list_devices() if self.core is not None else {"devices": []}
            devices = payload.get("devices") if isinstance(payload, dict) else []
        except Exception:  # noqa: BLE001
            devices = []
        for d in devices or []:
            if not isinstance(d, dict) or d.get("category") != "vacuum" or not d.get("online", True):
                continue
            st = d.get("state") if isinstance(d.get("state"), dict) else {}
            on = st.get("on_off") is True
            mode = str(st.get("mode") or "").lower()
            if on or mode in ("cleaning", "auto", "boost"):
                return {"active": True, "device": d.get("name") or d.get("id"), "device_id": d.get("id"), "mode": mode or "cleaning"}
        return {"active": False, "device": None, "device_id": None, "mode": None}

    def _detect_steam(self, now: float) -> dict[str, Any]:
        cached_at, result = self._steam_cache
        if now - cached_at < 5.0:
            return result
        try:
            result = self._steam_detector() or {"available": False, "active": False, "processes": []}
        except Exception:  # noqa: BLE001
            result = {"available": False, "active": False, "processes": []}
        if not isinstance(result, dict):
            result = {"available": False, "active": False, "processes": []}
        result = {
            "available": bool(result.get("available", True)),
            "active": bool(result.get("active")),
            "processes": [str(x) for x in (result.get("processes") or [])][:8],
        }
        self._steam_cache = (now, result)
        return result

    def _detect_phone(self) -> dict[str, Any]:
        devices: list[dict[str, Any]] = []
        if self.power is not None:
            try:
                cluster = self.power.cluster()
                devices = (cluster.get("devices") or []) if isinstance(cluster, dict) else []
            except Exception:  # noqa: BLE001
                devices = []
        phones = []
        for d in devices or []:
            if not isinstance(d, dict) or not d.get("online"):
                continue
            kind = d.get("kind") or ("phone" if str(d.get("platform") or "").lower() in PHONE_PLATFORMS else "other")
            if kind == "phone":
                phones.append(d)
        active_phone = None
        for d in phones:
            screen_on = d.get("screen_on")
            playing = screen_on is True
            if screen_on is None:
                # 老版本节点没有亮屏字段时的保守兜底：放电中且功耗高于待机门槛
                p = d.get("power_w")
                playing = bool(
                    d.get("battery_charging") is False
                    and isinstance(p, (int, float)) and p >= 1.2
                )
            if playing:
                active_phone = d
                break
        return {
            "active": active_phone is not None,
            "phone": (active_phone or {}).get("name") if active_phone else None,
            "count": len(phones),
            "screen_on_count": sum(1 for d in phones if d.get("screen_on") is True),
            "phones": [
                {
                    "name": d.get("name"), "battery_percent": d.get("battery_percent"),
                    "charging": d.get("battery_charging"), "screen_on": d.get("screen_on"),
                    "demo": bool(d.get("demo")),
                }
                for d in phones
            ],
        }

    def _watch_active(self, now: float) -> bool:
        if not self._watch or not self._watch.get("sleeping"):
            return False
        ts = self._watch.get("ts")
        if not isinstance(ts, (int, float)):
            return False
        return 0 <= now - float(ts) <= WATCH_SLEEP_TTL

    # ------------------------------------------------------------------ 输出
    def state(self) -> dict[str, Any]:
        now = float(self._now())
        with self._lock:
            override = self._scenario
            watch = dict(self._watch) if self._watch else None
        watch_active = self._watch_active(now)
        sweeping = self._detect_sweeping()
        steam = self._detect_steam(now)
        phone = self._detect_phone()
        bedtime = self._bedtime_info(now)

        if watch_active:
            auto_mode = "watch_sleep"
        elif sweeping["active"]:
            auto_mode = "sweeping"
        elif steam["active"]:
            auto_mode = "steam"
        elif phone["active"]:
            auto_mode = "phone"
        elif bedtime["in_window"]:
            auto_mode = "sleep_tip"
        else:
            auto_mode = "idle"

        mode = auto_mode if override == "auto" else override
        meta = MODE_META[mode]
        night_tip = bool(bedtime["in_window"] or override == "sleep_tip")

        if override == "auto":
            if mode == "watch_sleep":
                source = f"自动检测 · 手表睡眠信号（{str((watch or {}).get('source') or 'harmony_watch')}）"
            elif mode == "sweeping":
                source = f"自动检测 · {sweeping.get('device') or '扫地机器人'} 已开启清扫"
            elif mode == "steam":
                procs = "、".join(steam.get("processes") or [])
                source = f"自动检测 · Steam / 游戏进程（{procs}）" if procs else "自动检测 · Steam 进程"
            elif mode == "phone":
                source = f"自动检测 · 手机使用中（{phone.get('phone') or '手机节点'}）"
            elif mode == "sleep_tip":
                source = f"自动提示 · 夜深人静（{bedtime['start']}–{bedtime['end']}）"
            else:
                source = "自动检测 · 家中安静"
        else:
            label = next((s["label"] for s in SCENARIOS if s["id"] == override), override)
            source = f"手动场景 · {label}（演示 / 预览）"

        summary = meta["summary"]
        if mode == "phone" and phone.get("phone"):
            summary = f"检测到「{phone['phone']}」正在使用，大肥鱼窝在沙发上刷手机。"
        if mode == "steam" and (steam.get("processes") or []):
            summary = f"检测到台式机正在运行 Steam / 游戏进程（{'、'.join(steam['processes'][:3])}），大肥鱼在电脑桌前打 Steam 游戏。"
        if mode == "watch_sleep" and watch_active:
            src = str((watch or {}).get("source") or "harmony_watch")
            if src.startswith("harmony"):
                summary = "鸿蒙手表监测到已入睡，大肥鱼换上睡衣、躺在床上睡觉 💤"
            else:
                summary = f"睡眠信号（{src}）显示已入睡，大肥鱼换上睡衣、躺在床上睡觉 💤"
        night_note = ""
        if night_tip and mode in ("phone", "steam", "sweeping"):
            night_note = "夜深了，忙完记得早点休息 💤"

        return {
            "mode": mode,
            "scenario": override,
            "auto_mode": auto_mode,
            "emoji": meta["emoji"],
            "title": meta["title"],
            "summary": summary,
            "source": source,
            "prompt": mode in ("sleep_tip", "watch_sleep"),
            "night_tip": night_tip,
            "night_note": night_note,
            "bedtime": bedtime,
            "detected": {
                "sweeping": sweeping,
                "steam": steam,
                "phone": phone,
                "watch_sleep": {
                    "active": watch_active,
                    "source": (watch or {}).get("source") if watch else None,
                    "since": (watch or {}).get("since") if watch else None,
                },
                "night": {"in_window": bedtime["in_window"], "start": bedtime["start"], "end": bedtime["end"]},
            },
            "scenarios": SCENARIOS,
            "future": {
                "harmony_watch": "鸿蒙手表通过 POST /api/fish/signal 上报 {sleeping:true, source:'harmony_watch'} 后，自动进入穿睡衣在床上睡觉的 3D 状态。",
            },
            "ts": int(now * 1000),
        }