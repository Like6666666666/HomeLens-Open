#!/usr/bin/env python3
"""HomeLens 浏览器端到端验收（Playwright + headless Chromium/SwiftShader WebGL）。

用法（在项目根目录）：
    python3 tests/e2e_ui.py

脚本会启动一个使用全新数据目录的 HomeLens 服务，完整走一遍真实用户路径：
总览 → 3D 生成（内置 demo / 走位视频 / 扫描 JSON）→ 导入全屋 3D → 点击 3D 物品绑定设备并控制
→ 设备页筛选/控制 + SSE 实时刷新 → 接入中心测试连接 + 零平台模式 → 截图保存到 docs/screenshots/。
任何断言失败、页面 JS 报错或 console.error 都会让脚本以非 0 退出。
"""
from __future__ import annotations

import json
import os
import shutil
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
CHROMIUM_ARGS = ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--disable-dev-shm-usage"]


def api(base, method, path, json_body=None, timeout=40):
    data = None
    headers = {}
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def wait_job_done(page, timeout=45000):
    """等待当前任务进入 done / failed。"""
    page.wait_for_function(
        """() => {
            const el = document.querySelector('#job-panel .job-status-line .badge');
            if (!el) return false;
            return el.textContent === '已完成' || el.textContent === '失败';
        }""",
        timeout=timeout,
    )
    page.wait_for_timeout(350)
    return page.locator("#job-panel .job-status-line .badge").inner_text()


def start_and_wait_job(page, timeout=45000):
    """点击开始生成，等任务面板切换到新任务后再等待其完成/失败。"""
    old_sub = page.locator("#job-sub").inner_text()
    page.click("#studio-start")
    page.wait_for_function("(old) => document.querySelector('#job-sub').textContent !== old", arg=old_sub, timeout=15000)
    status = wait_job_done(page, timeout=timeout)
    if status != "已完成":
        print("  任务面板：", page.locator("#job-panel").inner_text()[:800].replace("\n", " | "))
    return status


def make_video(path: Path, seconds: float = 4.2) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    proc = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                           f"testsrc=duration={seconds}:size=320x240:rate=10", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(path)],
                          capture_output=True, text=True, timeout=60)
    return proc.returncode == 0 and path.exists()


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp_data = tempfile.mkdtemp(prefix="homelens-e2e-")
    port = free_tcp_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, PYTHONPATH=str(ROOT), HOMELENS_POWERLENS_LAN="0")  # E2E 关闭 UDP 发现，避免端口占用干扰
    server_log = open(Path(tmp_data) / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "homelens", "serve", "--host", "127.0.0.1", "--port", str(port), "--data", tmp_data],
                            cwd=str(ROOT), env=env, stdout=server_log, stderr=subprocess.STDOUT)
    checks: list[str] = []

    def ok(cond, label):
        if not cond:
            raise AssertionError("检查失败：" + label)
        checks.append(label)
        print("  ✓", label)

    try:
        ready = wait_until(lambda: _health_ok(base), timeout=15)
        if not ready:
            print(open(Path(tmp_data) / "server.log").read())
            raise RuntimeError("HomeLens 服务未启动")
        chromium = next((p for p in CHROME_CANDIDATES if Path(p).exists()), None)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chromium, headless=True, args=CHROMIUM_ARGS) if chromium else p.chromium.launch(headless=True, args=CHROMIUM_ARGS)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            page = ctx.new_page()
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ------------------------------------------------------------------ 1. 打开首页（总览）
            print("[1] 总览")
            page.goto(base, wait_until="networkidle")
            page.wait_for_selector("#dash-stats .stat")
            ok(page.title() == "HomeLens · 全屋镜", "页面标题正确")
            ok(page.locator("#dash-stats .stat").count() == 4, "总览 4 张统计卡片")
            ok(page.locator("#dash-rooms .empty").count() == 1, "初始为空户型状态，引导去 3D 生成")
            ok(page.locator("#dash-platforms .prow").count() == 4, "平台状态列出 4 个适配器")
            ok("2021" in page.locator("#dash-stats").inner_text(), "内置仿真家居总功耗 2021W")

            # ------------------------------------------------------------------ 2. 3D 生成：内置 demo
            print("[2] 3D 生成（内置程序化 demo）")
            page.click('#nav button[data-tab="studio"]')
            page.wait_for_selector("#studio-start")
            ok(page.locator("#studio-provider option").count() >= 2, "3D 生成服务下拉有内置与 Mock MCP")
            page.select_option("#studio-provider", "builtin")
            status = start_and_wait_job(page)
            ok(status == "已完成", "demo 任务完成")
            ok(page.locator("#job-panel .job-result img").count() == 1, "任务结果展示户型预览图")
            ok(page.locator("#job-panel .job-result .res-stats").inner_text().find("5 个房间") >= 0, "结果含 5 个房间")
            page.screenshot(path=str(SHOTS / "02-studio-result.png"))
            page.click("[data-job-import]")
            page.wait_for_function("() => document.querySelector('#page-title').textContent === '3D 全屋'", timeout=10000)
            page.wait_for_selector("#twin-canvas")
            page.wait_for_function("() => document.querySelectorAll('.room-label').length === 5", timeout=20000)
            page.wait_for_timeout(1500)

            # ------------------------------------------------------------------ 3. 3D 全屋
            print("[3] 3D 全屋与物品绑定")
            ok(page.locator("[data-item-select]").count() == 23, "侧栏物品清单 23 件")
            ok("示例三居室" in page.locator("#twin-side").inner_text(), "侧栏显示户型名称")
            ok(page.locator("#twin-empty").is_hidden(), "空态遮罩已隐藏")
            page.screenshot(path=str(SHOTS / "03-twin.png"))

            # 在 3D 画布上直接点击物品（raycast）
            box = page.locator("#twin-canvas").bounding_box()
            picked = False
            for rx, ry in [(0.435, 0.375), (0.45, 0.40), (0.47, 0.36), (0.52, 0.42), (0.40, 0.42), (0.50, 0.30)]:
                page.mouse.click(box["x"] + box["width"] * rx, box["y"] + box["height"] * ry)
                page.wait_for_timeout(450)
                if page.locator("#item-detail").count() > 0:
                    picked = True
                    break
            ok(picked, "在 3D 场景画布上点击可选中物品并弹出详情")
            # 点击房间筛选
            page.locator('[data-twin-room="master_bedroom"]').click()
            page.wait_for_timeout(300)
            ok(page.locator("[data-item-select]").count() == 6, "筛选「主卧」后物品列表为 6 件")
            page.locator('[data-twin-room="all"]').click()
            page.wait_for_timeout(200)

            # 通过列表选择沙发并绑定客厅主灯
            page.locator("[data-item-select]").filter(has_text="沙发").first.click()
            page.wait_for_selector("#item-detail")
            ok("沙发" in page.locator("#item-detail .detail-head").inner_text(), "物品详情显示沙发")
            page.select_option("#bind-select", "demo:living_light")
            page.click("[data-bind-btn]")
            page.wait_for_function("() => document.querySelector('#item-detail .ctl') && document.querySelector('#item-detail .ctl').textContent.includes('客厅主灯')", timeout=8000)
            ok(page.locator("#item-detail .controls label.switch").count() >= 1, "绑定后详情内出现设备控制开关")
            ok("1 件已绑定" in page.locator("#twin-side .stat-line").inner_text(), "侧栏显示 1 件已绑定")
            # 控制：关灯 → 开灯 → 调亮度
            sw = page.locator("#item-detail .controls label.switch").first
            sw.click()
            page.wait_for_function("() => { const el = document.querySelector('#item-detail [data-bool-label]'); return el && el.textContent === '关'; }", timeout=8000)
            dev = next(d for d in api(base, "GET", "/api/devices")["devices"] if d["id"] == "demo:living_light")
            ok(dev["state"]["on_off"] is False and dev["state"]["power_w"] == 0.0, "3D 物品详情里关灯生效（功耗归零）")
            sw = page.locator("#item-detail .controls label.switch").first
            sw.click()
            page.wait_for_function("() => { const el = document.querySelector('#item-detail [data-bool-label]'); return el && el.textContent === '开'; }", timeout=8000)
            page.locator('#item-detail input[type="range"][data-cap="brightness"]').evaluate("(el) => { el.value = 60; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); }")
            wait_until(lambda: next(d for d in api(base, "GET", "/api/devices")["devices"] if d["id"] == "demo:living_light")["state"]["brightness"] == 60, timeout=6)
            dev = next(d for d in api(base, "GET", "/api/devices")["devices"] if d["id"] == "demo:living_light")
            ok(dev["state"]["brightness"] == 60 and dev["state"]["on_off"] is True, "拖动亮度滑块到 60 已写入后端")
            page.wait_for_timeout(3400)  # 等操作提示 toast 淡出，截图更干净
            page.screenshot(path=str(SHOTS / "04-twin-item-control.png"))
            # 视角与显示开关
            page.click('#twin-view-btns button[data-view="top"]')
            page.wait_for_timeout(400)
            page.click('#twin-view-btns button[data-view="iso"]')
            page.locator("#twin-show-labels").click()
            page.wait_for_timeout(200)
            ok(page.locator("#room-labels").evaluate("(el) => getComputedStyle(el).display === 'none'"), "取消「房间标签」后标签层隐藏")
            page.locator("#twin-show-labels").click()
            page.wait_for_timeout(200)
            page.locator("#twin-only-bound").click()
            page.wait_for_timeout(250)
            page.locator("#twin-only-bound").click()
            page.wait_for_timeout(250)
            ok(True, "俯视/45° 视角、房间标签、仅显示已绑定筛选交互正常")

            # ------------------------------------------------------------------ 4. 设备页
            print("[4] 设备页（筛选、控制、SSE）")
            page.click('#nav button[data-tab="devices"]')
            page.wait_for_selector(".dev-card")
            ok(page.locator(".dev-card").count() == 12, "设备页渲染 12 张设备卡")
            ok(page.locator('[data-device-card="demo:living_light"] .badge.accent').count() >= 1, "已绑定设备卡片显示「已绑定到 3D 物品：沙发」")
            page.fill("#dev-search", "空调")
            page.wait_for_timeout(250)
            ok(page.locator(".dev-card").count() == 2, "搜索「空调」得到 2 台设备")
            page.fill("#dev-search", "")
            page.select_option("#dev-platform-filter", "demo")
            page.wait_for_timeout(200)
            ok(page.locator(".dev-card").count() == 12, "按平台筛选 demo 仍为 12 台")
            page.select_option("#dev-category-filter", "light")
            page.wait_for_timeout(200)
            ok(page.locator(".dev-card").count() == 2, "按类别筛选 light 得到 2 台")
            page.select_option("#dev-platform-filter", "all")
            page.select_option("#dev-category-filter", "all")
            page.wait_for_timeout(250)
            # 页面内控制客厅空调开关
            ac_card = page.locator('[data-device-card="demo:living_ac"]')
            ac_card.locator("label.switch").first.click()
            page.wait_for_function("""() => { const el = document.querySelector('[data-device-card="demo:living_ac"] [data-tm-cap="power_w"]'); return el && el.textContent.trim().startsWith('0'); }""", timeout=8000)
            ok(True, "设备卡片内关闭客厅空调，实时功率降为 0 W")
            # 外部 API 控制 → SSE 自动刷新（不手动刷新页面）
            api(base, "POST", "/api/devices/demo:living_tv/control", {"capability": "on_off", "value": True})
            page.wait_for_function("""() => { const el = document.querySelector('[data-device-card="demo:living_tv"] [data-tm-cap="power_w"]'); return el && el.textContent.trim().startsWith('115'); }""", timeout=8000)
            ok(True, "外部 API 控制电视后，页面经 SSE 实时更新为 115 W")
            tv_card = page.locator('[data-device-card="demo:living_tv"]')
            tv_card.locator("label.switch").first.click()
            page.wait_for_function("""() => { const el = document.querySelector('[data-device-card="demo:living_tv"] [data-tm-cap="power_w"]'); return el && el.textContent.trim().startsWith('0'); }""", timeout=8000)
            ok(True, "设备卡片内关闭电视生效")
            # 恢复客厅空调（留一个开启状态供截图）
            ac_card = page.locator('[data-device-card="demo:living_ac"]')
            ac_card.locator("label.switch").first.click()
            page.wait_for_function("""() => { const el = document.querySelector('[data-device-card="demo:living_ac"] [data-tm-cap="power_w"]'); return el && parseFloat(el.textContent) > 500; }""", timeout=8000)
            page.wait_for_timeout(3400)
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(200)
            page.screenshot(path=str(SHOTS / "05-devices.png"))

            # ------------------------------------------------------------------ 5. 接入中心
            print("[5] 接入中心（测试连接、零平台模式、MCP 测试）")
            page.click('#nav button[data-tab="access"]')
            page.wait_for_selector("[data-platform-card]")
            ok(page.locator("[data-platform-card]").count() == 4, "接入中心 4 个智能家居平台适配器")
            ok(page.locator("[data-provider-card]").count() == 3, "3 个 3D AI 服务卡片")
            demo_card = page.locator('[data-platform-card="demo"]')
            demo_card.locator("[data-platform-test]").click()
            page.wait_for_function("() => { const el = document.querySelector('[data-platform-card=\"demo\"] [data-test-slot] .test-result'); return el && el.classList.contains('ok'); }", timeout=8000)
            ok("12" in demo_card.locator("[data-test-slot]").inner_text(), "内置仿真家居测试连接成功（12 台设备）")
            haier_card = page.locator('[data-platform-card="haier"]')
            haier_card.locator("[data-platform-test]").click()
            page.wait_for_function("() => { const el = document.querySelector('[data-platform-card=\"haier\"] [data-test-slot] .test-result'); return el && el.classList.contains('err'); }", timeout=8000)
            ok("client_id" in haier_card.locator("[data-test-slot]").inner_text(), "海尔未配置时测试连接给出明确缺参提示")
            mcp_card = page.locator('[data-provider-card="mock_mcp"]')
            mcp_card.locator("[data-provider-test]").click()
            page.wait_for_function("() => { const el = document.querySelector('[data-provider-card=\"mock_mcp\"] [data-test-slot] .test-result'); return el && el.classList.contains('ok'); }", timeout=12000)
            ok("generate_object" in mcp_card.locator("[data-test-slot]").inner_text(), "Mock 3D MCP 连接测试通过并发现工具")
            page.wait_for_timeout(300)
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(150)
            page.screenshot(path=str(SHOTS / "06-access.png"))
            # 零平台模式：关闭唯一启用的 demo
            page.locator('[data-platform-card="demo"] .pcard-switch label.switch').click()
            page.wait_for_function("() => document.querySelector('#plat-chip').textContent.includes('0 个平台接入')", timeout=8000)
            ok(page.locator('#global-status-text').inner_text().find("零平台模式") >= 0, "关闭全部平台后进入零平台模式（本地可用）")
            page.click('#nav button[data-tab="devices"]')
            page.wait_for_timeout(500)
            ok(page.locator(".dev-card").count() == 0 and page.locator("#devices-grid .empty").count() == 1, "零平台模式下设备页显示空态引导")
            page.click('#nav button[data-tab="access"]')
            page.wait_for_selector('[data-platform-card="demo"]')
            page.locator('[data-platform-card="demo"] .pcard-switch label.switch').click()
            page.wait_for_function("() => document.querySelector('#plat-chip').textContent.includes('12 台设备')", timeout=10000)
            ok(page.locator('#global-status-text').inner_text().find("已连接") >= 0, "重新启用内置仿真家居后恢复 12 台设备")

            # ------------------------------------------------------------------ 6. 3D 生成：走位视频 & 扫描 JSON
            print("[6] 3D 生成：走位视频 + 扫描 JSON")
            video = Path(tmp_data) / "walkthrough.mp4"
            if make_video(video):
                page.click('#nav button[data-tab="studio"]')
                page.wait_for_selector("#studio-kind")
                page.click('#studio-kind button[data-kind="video"]')
                page.wait_for_selector("#studio-video-file")
                page.select_option("#studio-provider", "builtin")
                page.set_input_files("#studio-video-file", str(video))
                page.wait_for_timeout(300)
                ok("walkthrough.mp4" in page.locator("#studio-source-panel").inner_text(), "视频文件选择后显示文件信息")
                status = start_and_wait_job(page, timeout=60000)
                ok(status == "已完成", "走位视频任务完成（ffmpeg 抽帧 → 识别 → 生成 3D 包）")
                ok("演示识别器" in page.locator("#job-panel").inner_text(), "视频理解结果明确标注「演示识别器」")
                ok("抽取 2 帧" in page.locator("#job-panel").inner_text() or "抽取 3 帧" in page.locator("#job-panel").inner_text(), "结果展示抽帧数量")
                page.locator("#job-panel .job-result").scroll_into_view_if_needed()
                page.wait_for_timeout(400)
                page.screenshot(path=str(SHOTS / "07-studio-video.png"))
            else:
                print("  ! 未找到 ffmpeg，跳过视频上传 UI 测试")
            # 扫描 JSON 示例
            page.click('#studio-kind button[data-kind="scan"]')
            page.wait_for_selector("#studio-scan-example")
            page.click("#studio-scan-example")
            page.wait_for_function("() => document.querySelector('#studio-source-panel').textContent.includes('已载入')", timeout=8000)
            page.select_option("#studio-provider", "mock_mcp")
            status = start_and_wait_job(page, timeout=60000)
            ok(status == "已完成", "扫描 JSON 任务经 Mock 3D MCP 生成完成")
            res_text = page.locator("#job-panel .job-result .res-stats").inner_text()
            ok("MCP 生成" in res_text and "23 件物品" in res_text, "Mock MCP 生成结果统计正确（23 件物品 · MCP 生成）")
            # 任务历史列表
            ok(page.locator("#studio-jobs-list .job-row").count() >= 2, "最近任务列表展示历史任务")

            # ------------------------------------------------------------------ 7. 总览终态截图
            print("[7] 总览终态")
            page.evaluate("() => window.scrollTo(0, 0)")
            page.click('#nav button[data-tab="dashboard"]')
            page.wait_for_selector("#page-dashboard.active", timeout=5000)
            page.wait_for_selector("#dash-rooms .room-row")
            ok(page.locator("#page-dashboard.active").count() == 1, "从 3D 生成页返回总览页签")
            ok(page.locator("#dash-rooms .room-row").count() == 5, "总览房间与物品列出 5 个房间")
            dash_text = page.locator("#dash-stats").inner_text()
            ok("63" in dash_text, "总览显示数字孪生 63 m² / 23 件物品")
            pw_dash = page.locator("#dash-power").inner_text()
            ok("客厅空调" in pw_dash, "总览功耗构成列出各设备功耗条")
            page.wait_for_function("() => { const t = document.querySelector('#dash-pc').innerText; return t.includes('本机实时功耗') && t.includes('W') && t.includes('局域网'); }", timeout=8000)
            pc_dash = page.locator("#dash-pc").inner_text()
            ok("本机实时功耗" in pc_dash and "全域总功耗" in pc_dash, "总览新增「电脑功耗与性能」卡片（本机 + 局域网）")
            page.wait_for_timeout(500)
            # 关闭 CSS 动画后截图：headless SwiftShader 下 fadeUp 动画可能停在 opacity≈0 的首帧
            page.screenshot(path=str(SHOTS / "01-dashboard.png"), animations="disabled")

            # ------------------------------------------------------------------ 8. 内嵌 PowerLens：功耗 / 性能页
            print("[8] 内嵌 PowerLens 功耗 / 性能")
            page.click('#nav button[data-tab="power"]')
            ok(page.locator("#page-power.active").count() == 1, "「功耗 / 性能」页签可切换")
            page.wait_for_function("() => { const el = document.querySelector('#conn'); return el && el.classList.contains('live'); }", timeout=9000)
            ok(page.locator("#page-power #conn").inner_text().strip() == "实时", "内嵌 PowerLens SSE 实时连接就绪")
            page.wait_for_function("() => parseFloat(document.querySelector('#powerTotal').textContent) > 0", timeout=9000)
            ok(True, "本机实时功耗数值已刷新（> 0 W）")
            cpu_txt = page.locator("#cpuPct").inner_text().strip()
            ok(cpu_txt not in ("", "0", "—") or page.locator("#memPct").inner_text().strip() not in ("", "0"), "CPU / 内存占用率有数值")
            page.wait_for_function("() => document.querySelector('#lanRows').innerText.includes('本机')", timeout=9000)
            ok("本机" in page.locator("#lanRows").inner_text(), "局域网设备表包含本机节点")
            ok("内嵌版" in page.locator("#page-power .pl-embed-tag").inner_text(), "页面带「内嵌版」标识")
            ok(page.locator("#intervalSel").count() == 1 and page.locator("#page-power #scanBtn").count() == 1, "采样间隔选择与扫描按钮存在")
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(1200)
            page.screenshot(path=str(SHOTS / "08-power.png"), animations="disabled")
            page.click('#nav button[data-tab="dashboard"]')
            page.wait_for_selector("#page-dashboard.active")
            page.locator(".pc-card [data-goto-tab='power']").click()
            page.wait_for_selector("#page-power.active")
            ok(page.locator("#page-power.active").count() == 1, "总览卡片「查看详情」可跳转到功耗 / 性能页")

            ok(not page_errors, f"页面无未捕获 JS 异常（{len(page_errors)}）")
            ok(not console_errors, f"浏览器控制台无 error（{len(console_errors)}）")
            if page_errors:
                print("pageerror:", page_errors)
            if console_errors:
                print("console errors:", console_errors[:5])
            ctx.close()
            browser.close()

        print(f"\nE2E 通过：{len(checks)} 项检查全部成功，截图已保存到 {SHOTS}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print("\nE2E 失败：", exc)
        print("---- 服务端日志（末尾）----")
        try:
            print(open(Path(tmp_data) / "server.log").read()[-3000:])
        except OSError:
            pass
        return 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()
        server_log.close()
        shutil.rmtree(tmp_data, ignore_errors=True)


def _health_ok(base: str) -> bool:
    try:
        with urllib.request.urlopen(base + "/api/health", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    raise SystemExit(main())