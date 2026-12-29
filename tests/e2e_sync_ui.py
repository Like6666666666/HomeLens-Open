#!/usr/bin/env python3
"""局域网功耗上传同步浏览器端到端验收（Playwright）。

启动两个真实 HomeLens 服务：
  - 接收端：--host 0.0.0.0 --port <RECV_PORT>（默认用 8765，便于「检测局域网」默认端口发现）
  - 上传端：--host 127.0.0.1 --port <随机端口>
在浏览器里走真实用户路径：
  上传端「功耗 / 性能」→ 检测局域网 → 添加并上传 → 接收端页面出现同步设备与汇总功耗
  → 自动上传 → 手机快照亮屏 → 手机总耗电卡片 + 大肥鱼进入「玩手机」状态。

用法（项目根目录）：python3 tests/e2e_sync_ui.py
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import free_tcp_port, wait_until  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except Exception as exc:  # noqa: BLE001
    print("需要 playwright：", exc)
    raise SystemExit(2)

SHOTS = ROOT / "docs" / "screenshots"
CHROME_CANDIDATES = ["/usr/local/bin/chromium", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"]
CHROMIUM_ARGS = ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                 "--ignore-gpu-blocklist", "--disable-dev-shm-usage"]
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def http(base: str, method: str, path: str, body=None, timeout: float = 10.0):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    with OPENER.open(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def start_server(host: str, port: int, data_dir: str, log_path: Path):
    env = dict(os.environ, PYTHONPATH=str(ROOT), HOMELENS_POWERLENS_LAN="0")
    env.pop("HOMELENS_DEMO_PHONE", None)
    log = open(log_path, "w")
    proc = subprocess.Popen([sys.executable, "-m", "homelens", "serve", "--host", host, "--port", str(port), "--data", data_dir],
                            cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    return proc, log


def make_phone_payload():
    now_ms = int(time.time() * 1000)
    return {
        "schema": "homelens.power.sync.v1",
        "node_id": "e2e-phone-01",
        "name": "E2E 手机 · Android",
        "ip": "192.168.1.66",
        "http_port": 8765,
        "platform": "android",
        "platform_label": "Android",
        "version": "0.5.3",
        "sent_at": now_ms,
        "ttl_sec": 60,
        "snapshot": {
            "ts": now_ms,
            "host": {"name": "E2E 手机 · Android", "platform": "Android", "platform_id": "android", "version": "0.5.3"},
            "power": {
                "total_w": 4.8, "mode": "estimated", "source": "model", "today_wh": 18.5,
                "battery": {"percent": 71.0, "state": "Discharging", "charging": False,
                            "plugged": False, "screen_on": True, "temp_c": 32.5},
            },
            "cpu": {"percent": 24.0, "temp_c": 37.0},
            "memory": {"percent": 46.0, "used_gb": 3.6, "total_gb": 8.0},
            "network": {"down_mbps": 0.6, "up_mbps": 0.12},
            "thermal": {"max_temp_c": 37.0},
        },
    }


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp_recv = tempfile.mkdtemp(prefix="homelens-sync-ui-recv-")
    tmp_send = tempfile.mkdtemp(prefix="homelens-sync-ui-send-")
    recv_port = 8765 if port_free(8765) else free_tcp_port()
    send_port = free_tcp_port()
    recv_base = f"http://127.0.0.1:{recv_port}"
    send_base = f"http://127.0.0.1:{send_port}"
    procs = []
    checks: list[str] = []

    def ok(cond, label, extra=""):
        if not cond:
            raise AssertionError(f"检查失败：{label} {extra}")
        checks.append(label)
        print("  ✓", label + (f" :: {extra}" if extra else ""))

    try:
        for host, port, data, name in (("0.0.0.0", recv_port, tmp_recv, "recv"), ("127.0.0.1", send_port, tmp_send, "send")):
            proc, log = start_server(host, port, data, Path(data) / "server.log")
            procs.append((proc, log))
        ok(wait_until(lambda: _healthy(recv_base), timeout=18), "接收端 HomeLens 服务启动")
        ok(wait_until(lambda: _healthy(send_base), timeout=18), "上传端 HomeLens 服务启动")
        ok(wait_until(lambda: http(recv_base, "GET", "/api/powerlens/cluster")[1].get("summary", {}).get("power_total_w") is not None, timeout=12), "接收端 PowerLens 首帧就绪")
        ok(wait_until(lambda: http(send_base, "GET", "/api/powerlens/cluster")[1].get("summary", {}).get("power_total_w") is not None, timeout=12), "上传端 PowerLens 首帧就绪")

        _, r_sync = http(recv_base, "GET", "/api/powerlens/sync")
        ok(r_sync.get("ok") and r_sync["receive"].get("reachable") is True, "接收端监听 0.0.0.0，局域网可接收", r_sync["receive"].get("url", ""))
        _, s_sync = http(send_base, "GET", "/api/powerlens/sync")
        ok(s_sync["receive"].get("reachable") is False and "127.0.0.1" in s_sync["receive"].get("hint", ""), "上传端仅监听 127.0.0.1 时如实提示")

        with sync_playwright() as p:
            chromium = next((x for x in CHROME_CANDIDATES if Path(x).exists()), None)
            browser = p.chromium.launch(executable_path=chromium, headless=True, args=CHROMIUM_ARGS) if chromium else p.chromium.launch(headless=True, args=CHROMIUM_ARGS)
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
            errors: list[str] = []
            s_page = ctx.new_page()
            s_page.on("console", lambda m: errors.append("send console: " + m.text) if m.type == "error" else None)
            s_page.on("pageerror", lambda e: errors.append("send pageerror: " + str(e)))

            # ---------------- 上传端：功耗页 + 同步卡片
            print("[1] 上传端 功耗页同步卡片")
            s_page.goto(send_base, wait_until="networkidle")
            s_page.click('#nav button[data-tab="power"]')
            s_page.wait_for_selector("#lanSyncCard")
            s_page.wait_for_function("() => document.querySelector('#syncStatus') && !document.querySelector('#syncStatus').textContent.includes('正在读取')", timeout=10000)
            card_text = s_page.locator("#lanSyncCard").inner_text()
            ok("局域网功耗上传同步" in card_text, "功耗页显示「局域网功耗上传同步」卡片")
            ok(s_page.locator("#syncRecvTag").inner_text() == "仅本机可访问", "上传端本机接收地址标记为仅本机")
            ok("还没有上传目标" in s_page.locator("#syncTargets").inner_text(), "初始无同步目标")
            s_page.locator("#lanSyncCard").scroll_into_view_if_needed()
            s_page.wait_for_timeout(300)
            s_page.screenshot(path=str(SHOTS / "09-sync-before.png"))

            # ---------------- 检测局域网 → 添加并上传
            print("[2] 检测局域网 → 添加并上传")
            s_page.click("#syncDiscoverBtn")
            s_page.wait_for_function("() => document.querySelector('#syncMsg').textContent.includes('发现') || document.querySelector('#syncMsg').textContent.includes('未发现')", timeout=20000)
            cands_text = s_page.locator("#syncCandidates").inner_text()
            ok(f"127.0.0.1:{recv_port}" in cands_text or f":{recv_port}" in cands_text, "检测局域网发现接收端候选", cands_text[:120].replace("\n", " | "))
            btn = s_page.locator("#syncCandidates button[data-sync-cand-add]").first
            ok(btn.count() == 1, "候选项出现「添加并上传」按钮")
            btn.click()
            s_page.wait_for_function("() => document.querySelector('#syncMsg').textContent.includes('已添加并上传成功')", timeout=15000)
            ok("已添加并上传成功" in s_page.locator("#syncMsg").inner_text(), "点击「添加并上传」成功")
            ok(f":{recv_port}" in s_page.locator("#syncTargets").inner_text(), "上传目标列表出现接收端")
            ok("1/1 成功" in s_page.locator("#syncPushSummary").inner_text(), "上传摘要显示 1/1 成功", s_page.locator("#syncPushSummary").inner_text())

            # 后端校验：接收端入库 & 总功耗 = 本机 + 上传端
            def recv_cluster():
                return http(recv_base, "GET", "/api/powerlens/cluster")[1]

            ok(wait_until(lambda: any(d.get("pushed") for d in recv_cluster().get("devices", [])), timeout=8), "接收端 /api/cluster 出现 pushed 上传设备")
            rc = recv_cluster()
            pushed = next(d for d in rc["devices"] if d.get("pushed"))
            self_dev = next(d for d in rc["devices"] if d.get("is_self"))
            ok(pushed["online"] is True and pushed["sync_mode"] == "push", "上传设备在线且 sync_mode=push")
            exp = round((self_dev.get("power_w") or 0) + (pushed.get("power_w") or 0), 1)
            ok(abs(rc["summary"]["power_total_w"] - exp) < 0.05, "接收端总功耗已累加同步设备", f"total={rc['summary']['power_total_w']} exp={exp}")
            saved = Path(tmp_recv) / "powerlens" / "sync_received.json"
            ok(saved.exists() and json.loads(saved.read_text(encoding="utf-8")).get("nodes"), "接收数据已落盘 sync_received.json")

            # ---------------- 接收端页面：已接收设备 + 汇总
            print("[3] 接收端 功耗页展示同步结果")
            r_page = ctx.new_page()
            r_page.on("console", lambda m: errors.append("recv console: " + m.text) if m.type == "error" else None)
            r_page.on("pageerror", lambda e: errors.append("recv pageerror: " + str(e)))
            r_page.goto(recv_base, wait_until="networkidle")
            r_page.click('#nav button[data-tab="power"]')
            r_page.wait_for_selector("#lanSyncCard")
            r_page.wait_for_function("() => { const el = document.querySelector('#syncReceived'); return el && el.querySelectorAll('.sync-recv-row').length >= 1; }", timeout=12000)
            recv_text = r_page.locator("#syncReceived").inner_text()
            ok(r_page.locator("#syncReceived .sync-recv-row").count() >= 1 and "在线" in recv_text, "接收端页面展示已接收设备", recv_text[:100].replace("\n", " | "))
            ok("已接收 1 台" in r_page.locator("#syncStatus").inner_text() or "1 台" in r_page.locator("#syncReceivedSummary").inner_text(), "接收端汇总显示已接收台数", r_page.locator("#syncStatus").inner_text())
            tag = r_page.locator("#syncRecvTag").inner_text()
            ok(tag == "局域网可接收", "接收端显示「局域网可接收」", tag)
            r_page.locator("#lanSyncCard").scroll_into_view_if_needed()
            r_page.wait_for_timeout(500)
            r_page.screenshot(path=str(SHOTS / "10-sync-received.png"))

            # ---------------- 自动上传开关
            print("[4] 自动上传开关")
            s_page.bring_to_front()
            s_page.locator("#syncAuto").check()
            ok(wait_until(lambda: http(send_base, "GET", "/api/powerlens/sync")[1].get("auto") is True, timeout=5), "开启自动上传写入后端")
            before_total = http(recv_base, "GET", "/api/powerlens/sync")[1].get("receive_total", 0)
            s_page.fill("#syncInterval", "1")
            s_page.locator("#syncInterval").dispatch_event("change")
            ok(wait_until(lambda: http(recv_base, "GET", "/api/powerlens/sync")[1].get("receive_total", 0) > before_total, timeout=8), "自动上传持续同步（接收次数增长）")
            s_page.locator("#syncAuto").uncheck()
            ok(wait_until(lambda: http(send_base, "GET", "/api/powerlens/sync")[1].get("auto") is False, timeout=5), "关闭自动上传写入后端")

            # ---------------- 手机上传 → 手机总耗电 + 大肥鱼
            print("[5] 手机快照上传 → 手机总耗电 + 大肥鱼联动")
            status, up = http(recv_base, "POST", "/api/powerlens/sync/upload", make_phone_payload())
            ok(status == 200 and up.get("ok"), "手机快照上传被接收", str(up.get("message")))
            rc2 = recv_cluster()
            phone = rc2["summary"]["phone"]
            ok(phone["devices_online"] >= 1 and abs(phone["power_total_w"] - 4.8) < 0.3, "手机汇总计入上传手机功耗", f"{phone['power_total_w']}W")
            ok(phone["screen_on_count"] >= 1 and abs(phone["battery_percent"] - 71.0) < 0.2, "手机亮屏 / 电量进入汇总")
            ok(wait_until(lambda: http(recv_base, "GET", "/api/fish/state")[1].get("mode") == "phone", timeout=5), "大肥鱼自动切到玩手机状态")
            r_page.reload(wait_until="networkidle")
            r_page.wait_for_selector("#dash-phone-card")
            r_page.wait_for_function("() => { const el = document.querySelector('#dash-phone-card'); return el && el.textContent.includes('4.8'); }", timeout=12000)
            dash_phone = r_page.locator("#dash-phone-card").inner_text()
            ok("4.8" in dash_phone and "71%" in dash_phone, "总览手机总耗电卡片显示上传手机数据", dash_phone[:100].replace("\n", " | "))
            r_page.click('#nav button[data-tab="power"]')
            r_page.wait_for_selector("#lanSyncCard")
            r_page.wait_for_function("() => document.querySelector('#syncReceived').textContent.includes('E2E 手机')", timeout=12000)
            ok("E2E 手机" in r_page.locator("#syncReceived").inner_text(), "接收端已接收列表出现上传手机")
            r_page.locator("#lanSyncCard").scroll_into_view_if_needed()
            r_page.wait_for_timeout(500)
            r_page.screenshot(path=str(SHOTS / "11-sync-phone.png"))

            ok(not errors, "浏览器无 JS 错误", "; ".join(errors)[:200])
            browser.close()

        print(f"\n=== 局域网同步 UI 验收 {len(checks)}/{len(checks)} PASS ===")
        return 0
    finally:
        for proc, log in procs:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            try:
                log.close()
            except Exception:  # noqa: BLE001
                pass


def _healthy(base: str) -> bool:
    try:
        with OPENER.open(base + "/api/health", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    raise SystemExit(main())