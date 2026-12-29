/* PowerLens 前端面板：零依赖，Canvas 自绘曲线 + SSE 实时推送 */
/* PowerLens 面板（内嵌进 HomeLens「功耗 / 性能」页签）：零依赖，Canvas 自绘曲线 + SSE 实时推送。
 * 源自 PowerLens v0.1.0 web/app.js，仅把 API 基址切到 /api/powerlens 并补充内嵌版标识。 */
(function () {
  "use strict";
  const API = "/api/powerlens";

  const $ = (id) => document.getElementById(id);
  const MAX_POINTS = 180;

  const C = {
    cpu: "#63f0be",
    mem: "#6cb8ff",
    gpu: "#b690ff",
    down: "#6cb8ff",
    up: "#ff8fc7",
    grid: "rgba(255,255,255,0.055)",
    axis: "#5d6e83",
  };

  const BREAKDOWN = [
    { key: "cpu", label: "CPU", color: "#63f0be" },
    { key: "gpu", label: "GPU", color: "#b690ff" },
    { key: "dram", label: "内存", color: "#6cb8ff" },
    { key: "storage", label: "存储", color: "#ffc46b" },
    { key: "network", label: "网络", color: "#ff8fc7" },
    { key: "display", label: "屏幕", color: "#8de0ff" },
    { key: "base", label: "主板等", color: "#55657a" },
  ];

  const MODE_TEXT = {
    measured: "实测",
    hybrid: "半实测",
    estimated: "模型估算",
    unavailable: "不可用",
  };

  const num = (v, d = 1) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d));

  function duration(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    const s = Math.max(0, Math.round(seconds));
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (d > 0) return `${d}天${h}小时`;
    if (h > 0) return `${h}小时${m}分`;
    if (m > 0) return `${m}分`;
    return `${s}秒`;
  }

  function minutesLabel(min) {
    if (min === null || min === undefined) return "—";
    const m = Math.round(min);
    return m >= 60 ? `${Math.floor(m / 60)}小时${m % 60}分` : `${m}分钟`;
  }

  /* ---------------------------------------------------------- 曲线图 */
  class Trend {
    constructor(canvas, series, opts) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.series = series;
      this.opts = opts || {};
      this.data = {};
      series.forEach((s) => (this.data[s.key] = []));
      this.resize();
      window.addEventListener("resize", () => this.resize());
    }

    resize() {
      const dpr = window.devicePixelRatio || 1;
      const rect = this.canvas.getBoundingClientRect();
      this.w = Math.max(120, rect.width);
      this.h = Math.max(80, rect.height || 150);
      this.canvas.width = Math.round(this.w * dpr);
      this.canvas.height = Math.round(this.h * dpr);
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.draw();
    }

    push(values) {
      this.series.forEach((s) => {
        const arr = this.data[s.key];
        const v = values[s.key];
        arr.push(v === null || v === undefined || Number.isNaN(Number(v)) ? null : Number(v));
        while (arr.length > MAX_POINTS) arr.shift();
      });
      this.draw();
    }

    draw() {
      const ctx = this.ctx;
      const w = this.w;
      const h = this.h;
      const padL = 34;
      const padR = 8;
      const padT = 8;
      const padB = 18;
      ctx.clearRect(0, 0, w, h);

      let peak = 0;
      this.series.forEach((s) => this.data[s.key].forEach((v) => { if (v !== null && v > peak) peak = v; }));
      let max = this.opts.fixedMax || peak * 1.25;
      max = Math.max(max, this.opts.minMax || 10);
      if (!isFinite(max) || max <= 0) max = 10;

      const plotW = w - padL - padR;
      const plotH = h - padT - padB;
      const y = (v) => padT + plotH - (Math.min(v, max) / max) * plotH;

      ctx.font = "9.5px -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif";
      ctx.fillStyle = C.axis;
      ctx.strokeStyle = C.grid;
      ctx.lineWidth = 1;

      for (let i = 0; i <= 3; i++) {
        const v = (max / 3) * i;
        const yy = Math.round(y(v)) + 0.5;
        ctx.beginPath();
        ctx.moveTo(padL, yy);
        ctx.lineTo(w - padR, yy);
        ctx.stroke();
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        ctx.fillText(v >= 100 ? v.toFixed(0) : v.toFixed(v < 10 ? 1 : 0), padL - 6, yy);
      }

      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      ctx.fillText(`-${MAX_POINTS}s`, padL, h - 5);
      ctx.textAlign = "right";
      ctx.fillText("现在", w - padR, h - 5);

      const step = plotW / (MAX_POINTS - 1);
      let drew = false;

      this.series.forEach((s) => {
        const arr = this.data[s.key];
        if (!arr.length) return;
        const pts = [];
        for (let i = 0; i < arr.length; i++) {
          const v = arr[i];
          const idxFromRight = arr.length - 1 - i;
          const x = w - padR - idxFromRight * step;
          if (v === null) { pts.push(null); continue; }
          pts.push([x, y(v)]);
        }
        const valid = pts.filter(Boolean);
        if (!valid.length) return;
        drew = true;

        if (s.area) {
          const grad = ctx.createLinearGradient(0, padT, 0, padT + plotH);
          grad.addColorStop(0, hexA(s.color, 0.28));
          grad.addColorStop(1, hexA(s.color, 0));
          ctx.beginPath();
          ctx.moveTo(valid[0][0], padT + plotH);
          valid.forEach((p) => ctx.lineTo(p[0], p[1]));
          ctx.lineTo(valid[valid.length - 1][0], padT + plotH);
          ctx.closePath();
          ctx.fillStyle = grad;
          ctx.fill();
        }

        ctx.beginPath();
        let started = false;
        pts.forEach((p) => {
          if (!p) { started = false; return; }
          if (!started) { ctx.moveTo(p[0], p[1]); started = true; }
          else ctx.lineTo(p[0], p[1]);
        });
        ctx.strokeStyle = s.color;
        ctx.lineWidth = s.width || 1.8;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        if (s.glow !== false) {
          ctx.shadowColor = hexA(s.color, 0.55);
          ctx.shadowBlur = 7;
        }
        ctx.stroke();
        ctx.shadowBlur = 0;

        const last = valid[valid.length - 1];
        ctx.beginPath();
        ctx.arc(last[0], last[1], 2.4, 0, Math.PI * 2);
        ctx.fillStyle = s.color;
        ctx.fill();
      });

      if (!drew) {
        ctx.fillStyle = "#55657a";
        ctx.textAlign = "center";
        ctx.fillText("等待采样数据…", padL + plotW / 2, padT + plotH / 2);
      }
    }
  }

  function hexA(hex, alpha) {
    const h = hex.replace("#", "");
    const r = parseInt(h.substring(0, 2), 16);
    const g = parseInt(h.substring(2, 4), 16);
    const b = parseInt(h.substring(4, 6), 16);
    return `rgba(${r},${g},${b},${alpha})`;
  }

  const chartPower = new Trend($("chartPower"), [{ key: "power", color: C.cpu, area: true }], { minMax: 20 });
  const chartLoad = new Trend(
    $("chartLoad"),
    [
      { key: "cpu", color: C.cpu },
      { key: "gpu", color: C.gpu },
      { key: "mem", color: C.mem, width: 1.2, glow: false },
    ],
    { fixedMax: 100 }
  );
  const chartNet = new Trend(
    $("chartNet"),
    [
      { key: "down", color: C.down, area: true },
      { key: "up", color: C.up, width: 1.4, glow: false },
    ],
    { minMax: 1 }
  );

  const chartCluster = new Trend($("chartCluster"), [{ key: "power", color: C.cpu, area: true }], { minMax: 50 });
  let clusterSeeded = false;

  function esc(v) {
    return String(v === null || v === undefined ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /* ---------------------------------------------------------- 局域网聚合 */
  const MODE_SHORT = { measured: "实测", hybrid: "半实测", estimated: "估算" };

  function renderCluster(data) {
    const enabled = data.enabled !== false;
    const isNative = !!data.native;
    const s = data.summary || {};
    const devices = data.devices || [];
    const online = Number(s.devices_online || 0);

    if (isNative) {
      $("lanPill").textContent = "Android 本机";
    } else {
      $("lanPill").textContent = enabled ? `局域网 ${online} 台` : "局域网已关闭";
    }
    let status = enabled
      ? `${online} / ${devices.length} 台在线 · 每 2 秒自动刷新`
      : "局域网功能已关闭（--no-lan）";
    if (isNative) status = "Android 本机模式 · 每 1 秒本机采集 · 离线可用";
    if (enabled && !isNative && data.udp_error) status += ` · ${data.udp_error}`;
    $("lanStatus").textContent = status;
    $("lanControls").style.display = enabled && !isNative ? "" : "none";

    $("lanTotalW").textContent = num(s.power_total_w, 1);
    const pm = s.power_by_mode || {};
    const estN = Number(s.power_estimated_devices || 0);
    $("lanModes").textContent =
      `实测 ${num(pm.measured, 1)} · 半实测 ${num(pm.hybrid, 1)} · 估算 ${num(pm.estimated, 1)} W` +
      (estN ? `（${estN} 台为估算）` : "");

    $("lanOnline").textContent = `${online} 台`;
    const plat = s.platforms || {};
    const platKeys = Object.keys(plat);
    $("lanPlatforms").textContent = platKeys.length ? platKeys.map((k) => `${k} × ${plat[k]}`).join(" · ") : "—";

    $("lanAvgCpu").textContent = s.avg_cpu_percent === null || s.avg_cpu_percent === undefined ? "—" : `${num(s.avg_cpu_percent, 1)}%`;
    $("lanPeakCpu").textContent = s.max_cpu_percent === null || s.max_cpu_percent === undefined ? "单机峰值 —" : `单机峰值 ${num(s.max_cpu_percent, 1)}%`;

    $("lanMem").textContent = s.mem_total_gb ? `${num(s.mem_used_gb, 1)} / ${num(s.mem_total_gb, 0)} GB` : "—";
    $("lanMemSub").textContent = s.mem_percent === null || s.mem_percent === undefined ? "总占用 —" : `总占用 ${num(s.mem_percent, 0)}%`;

    $("lanNet").textContent = `↓ ${num(s.net_down_mbps, 2)}  ↑ ${num(s.net_up_mbps, 2)}`;
    $("lanTodayWh").textContent = `${num(s.today_wh, 2)} Wh`;
    $("lanCost").textContent = `≈ ¥ ${num(s.today_cost, 3)} · 各机按本地电价`;

    renderPhoneSummary(s.phone, devices);
    renderLanSync(data.sync);

    const tbody = $("lanRows");
    tbody.innerHTML = "";
    if (!devices.length) {
      tbody.innerHTML = '<tr><td colspan="10"><div class="lan-empty">暂无设备。等待局域网信标，或在下方手动添加设备 / 扫描网段。</div></td></tr>';
    }
    devices.forEach((d) => {
      const tr = document.createElement("tr");
      if (d.is_self) tr.className = "self";
      const dotCls = d.is_self ? "dot self" : d.online ? "dot on" : "dot";
      const tags = (d.is_self ? '<span class="tag">本机</span>' : "") +
        (d.kind === "phone" ? '<span class="tag phone-tag">📱 手机</span>' : "") +
        (d.pushed ? '<span class="tag sync-tag" title="该设备通过局域网主动上传功耗快照">⬆ 上传同步</span>' : "") +
        (d.demo ? '<span class="tag demo-tag">演示</span>' : "") +
        (d.manual && !d.is_self ? '<span class="tag manual">手动</span>' : "");
      const hasPower = d.power_w !== null && d.power_w !== undefined && Number.isFinite(Number(d.power_w));
      let powerCell;
      if (!d.online) powerCell = '<span style="color:#63748a">离线</span>';
      else if (!hasPower) powerCell = "—";
      else {
        const mode = d.power_mode || "";
        powerCell = `${num(d.power_w, 1)} W` +
          (mode ? ` <span class="tag m-${esc(mode)}">${MODE_SHORT[mode] || esc(mode)}</span>` : "");
      }
      const cpuCell = d.online && d.cpu_percent !== null && d.cpu_percent !== undefined ? `${num(d.cpu_percent, 0)}%` : "—";
      const memCell = d.online && d.mem_percent !== null && d.mem_percent !== undefined
        ? `${num(d.mem_percent, 0)}% · ${num(d.mem_used_gb, 1)} GB` : "—";
      const tempCell = d.online && d.temp_c !== null && d.temp_c !== undefined ? `${num(d.temp_c, 0)} °C` : "—";
      let batteryCell = "—";
      if (d.online && d.battery_percent !== null && d.battery_percent !== undefined) {
        const pct = Math.max(0, Math.min(100, Number(d.battery_percent)));
        const charging = d.battery_charging || d.battery_state === "Charging" || d.battery_state === "Full";
        const stateText = d.battery_state || (charging ? "Charging" : "Discharging");
        batteryCell = `<div class="batt-cell" title="${esc(stateText)}${d.screen_on ? " · 屏幕亮着" : " · 屏幕熄灭"}${d.battery_temp_c != null ? " · " + num(d.battery_temp_c, 1) + "°C" : ""}">` +
          `<span class="batt-mini"><i style="width:${pct}%"></i></span>` +
          `<span class="batt-num">${charging ? "⚡" : ""}${num(pct, 0)}%</span>` +
          (d.screen_on ? '<span class="tag screen-on">亮屏</span>' : "") + `</div>`;
      }
      const todayCell = d.online && d.today_wh !== null && d.today_wh !== undefined ? `${num(d.today_wh, 2)} Wh` : "—";
      const removeBtn = d.manual && !d.is_self
        ? `<button class="btn ghost" data-remove="${esc(d.key)}" title="移除这台设备">移除</button>` : "";
      const locateId = d.is_self ? "self" : String(d.key || d.node_id || `${d.ip}:${d.port}`);
      const locateBtn = `<button class="btn ghost" data-locate-pc="${esc(locateId)}" title="在 3D 全屋中定位这台电脑：先聚焦房间，再次点击聚焦电脑 3D 模型并查看功耗性能">📍 3D 定位</button>`;
      const actionBtns = `<div class="lan-actions">${locateBtn}${removeBtn}</div>`;
      const errAttr = d.error ? ` title="${esc(d.error)}"` : "";
      tr.innerHTML =
        `<td><i class="${dotCls}"></i><span${errAttr}>${esc(d.name)}</span>${tags}</td>` +
        `<td>${esc(d.ip)}:${esc(d.port)}</td>` +
        `<td>${esc(d.platform_label || "—")}</td>` +
        `<td>${powerCell}</td>` +
        `<td>${cpuCell}</td>` +
        `<td>${memCell}</td>` +
        `<td>${tempCell}</td>` +
        `<td>${batteryCell}</td>` +
        `<td>${todayCell}</td>` +
        `<td>${actionBtns}</td>`;
      tbody.appendChild(tr);
    });

    const history = Array.isArray(data.history) ? data.history : [];
    if (!clusterSeeded && history.length) {
      chartCluster.data.power = history.map((p) => p.power);
      chartCluster.draw();
      clusterSeeded = true;
    } else if (clusterSeeded) {
      chartCluster.push({ power: Number(s.power_total_w || 0) });
    }
  }

  /* ---------------------------------------------------------- 手机功耗总耗电 */
  function renderPhoneSummary(phone, devices) {
    const stats = $("phoneStats");
    const list = $("phoneList");
    const status = $("phoneStatus");
    if (!stats || !list || !status) return;
    const ph = phone || { devices_total: 0, devices_online: 0, power_total_w: 0, today_wh: 0, today_cost: 0,
      battery_percent: null, charging_count: 0, screen_on_count: 0, phones: [] };
    const phones = Array.isArray(ph.phones) ? ph.phones : (devices || []).filter((d) => d.kind === "phone");
    const online = phones.filter((d) => d.online);
    const pct = ph.battery_percent;
    const hasPct = pct !== null && pct !== undefined;
    status.textContent = phones.length
      ? `${online.length} / ${phones.length} 台手机在线 · 每 2 秒自动汇总 · 电费按本地电价`
      : "还没有发现手机节点在线";

    stats.innerHTML =
      `<div class="pstat hero"><span>手机总功耗</span><b><em id="phoneTotalW">${num(ph.power_total_w, 1)}</em><small>W</small></b><small>${online.length ? online.length + " 台在线" : "等待手机节点"}</small></div>` +
      `<div class="pstat"><span>今日总耗电</span><b id="phoneTodayWh">${num(ph.today_wh, 2)}<small>Wh</small></b><small>手机节点累计</small></div>` +
      `<div class="pstat"><span>今日电费</span><b id="phoneCost">¥ ${num(ph.today_cost, 3)}</b><small>按本地电价估算</small></div>` +
      `<div class="pstat"><span>平均电量</span><b id="phoneBatteryPct">${hasPct ? num(pct, 0) + "%" : "—"}</b><small>${online.length ? "在线手机平均" : "暂无数据"}</small></div>` +
      `<div class="pstat"><span>充电中</span><b id="phoneCharging">${Number(ph.charging_count || 0)} 台</b><small>⚡ 正在补电</small></div>` +
      `<div class="pstat"><span>亮屏中</span><b id="phoneScreenOn">${Number(ph.screen_on_count || 0)} 台</b><small>📱 正在使用</small></div>` +
      (hasPct
        ? `<div class="phone-batt-strip"><span>手机平均电量</span><div class="batt-bar"><span style="width:${Math.max(0, Math.min(100, Number(pct)))}%"></span></div><b>${num(pct, 0)}%</b></div>`
        : "");

    if (!phones.length) {
      list.innerHTML =
        '<div class="lan-empty">还没有手机节点。把 HomeLens APK 装到 Android 手机并接入同一 Wi-Fi 即会自动上报电池、充电、亮屏与功耗；' +
        '同一局域网内运行 PowerLens 的手机 / 电脑节点也会被自动识别汇总。<br>' +
        '预览演示数据：设置环境变量 <code>HOMELENS_DEMO_PHONE=1</code> 后重启 HomeLens。</div>';
      return;
    }
    list.innerHTML = phones.map((d) => {
      const p = d.battery_percent;
      const hasB = p !== null && p !== undefined;
      const charging = d.battery_charging || d.battery_state === "Charging" || d.battery_state === "Full";
      const stateMap = { Charging: "充电中", Discharging: "放电中", Full: "已充满", "Not charging": "未充电" };
      const tags = (d.is_self ? '<span class="tag">本机</span>' : "") +
        (d.pushed ? '<span class="tag sync-tag" title="通过局域网上传同步接入">⬆ 同步</span>' : "") +
        (d.demo ? '<span class="tag demo-tag">演示</span>' : "") +
        (d.online ? (d.screen_on ? '<span class="tag screen-on">亮屏</span>' : "") : '<span class="tag">离线</span>');
      const locateId = d.is_self ? "self" : String(d.key || d.node_id || "");
      return `<div class="phone-row${d.online ? "" : " offline"}">` +
        `<div class="phone-ico">📱</div>` +
        `<div class="phone-main"><div class="phone-name">${esc(d.name || "手机节点")}${tags}</div>` +
        `<div class="phone-meta">${esc(d.platform_label || d.platform || "—")}${d.ip ? " · " + esc(d.ip) + ":" + esc(d.port) : ""}</div></div>` +
        `<div class="phone-power"><b>${d.online ? num(d.power_w, 1) + " W" : "—"}</b><small>${d.online ? "今日 " + num(d.today_wh, 2) + " Wh" : "离线"}</small></div>` +
        (hasB
          ? `<div class="phone-batt"><div class="phone-batt-top"><span>${charging ? "⚡ " : ""}${num(p, 0)}%</span><small>${esc(stateMap[d.battery_state] || d.battery_state || (charging ? "充电中" : "放电中"))}</small></div>` +
            `<div class="batt-bar"><span style="width:${Math.max(0, Math.min(100, Number(p)))}%"></span></div></div>`
          : '<div class="phone-batt"><small class="muted">未上报电量</small></div>') +
        (d.online && locateId ? `<button class="btn ghost sm" data-locate-pc="${esc(locateId)}" title="在 3D 全屋中定位这台手机">📍 3D</button>` : "") +
        `</div>`;
    }).join("");
  }

  /* ---------------------------------------------------------- 局域网功耗上传同步 */
  let syncCandidatesData = [];
  let syncCandidatesMeta = null;
  let syncCandRenderKey = "";
  let syncTargetsRenderKey = "";
  let syncReceivedRenderKey = "";
  let syncRecvStatsRenderKey = "";
  let syncControlsBusy = false;

  function fmtTime(ms) {
    if (!ms) return "—";
    try {
      const d = new Date(Number(ms));
      if (Number.isNaN(d.getTime())) return "—";
      return d.toLocaleTimeString("zh-CN", { hour12: false });
    } catch (err) {
      return "—";
    }
  }

  function setSyncMsg(text) {
    const el = $("syncMsg");
    if (el) el.textContent = text || "";
  }

  function renderSyncCandidates() {
    const box = $("syncCandidates");
    if (!box) return;
    // 轮询每 2 秒重绘整个面板：候选列表内容未变化时不重写 DOM，避免点击时按钮被替换
    const renderKey = JSON.stringify([syncCandidatesMeta, syncCandidatesData]);
    if (renderKey === syncCandRenderKey) return;
    syncCandRenderKey = renderKey;
    if (!syncCandidatesData.length) {
      if (syncCandidatesMeta && syncCandidatesMeta.done) {
        box.innerHTML = `<div class="sync-empty">网段 ${esc(syncCandidatesMeta.cidr || "")} 未发现其他 HomeLens 主机（端口 ${esc(String(syncCandidatesMeta.port || 8765))}）。请确认对方以 <code>--host 0.0.0.0</code> 启动且在同一 Wi-Fi / 局域网。</div>`;
      } else {
        box.innerHTML = "";
      }
      return;
    }
    const rows = syncCandidatesData.map((c) => {
      const tags = (c.sync_enabled ? '<span class="tag">可接收上传</span>' : '<span class="tag manual">旧版/未开启同步</span>') +
        (c.known_peer ? '<span class="tag">信标发现</span>' : "");
      const btn = c.already_target
        ? '<button class="btn ghost sm" type="button" disabled>已添加</button>'
        : `<button class="btn sm" type="button" data-sync-cand-add="${esc(c.address)}">添加并上传</button>`;
      return `<div class="sync-target"><div><b>${esc(c.name || c.ip)}${tags}</b>` +
        `<small>${esc(c.address)} · ${esc(c.platform_label || c.platform || "未知平台")}${c.version ? " · v" + esc(c.version) : ""}</small></div>${btn}</div>`;
    }).join("");
    box.innerHTML = `<div class="sync-cand-head">发现 ${syncCandidatesData.length} 台可能的接收端（${esc(syncCandidatesMeta.cidr || "")}）</div>${rows}`;
  }

  function renderLanSync(sync) {
    const statusEl = $("syncStatus");
    if (!statusEl) return;
    const avail = sync && sync.available !== false && sync.receive;
    const toggleControls = (disabled) => {
      ["syncPushBtn", "syncDiscoverBtn", "syncAuto", "syncInterval", "syncTargetAdd"].forEach((id) => {
        const el = $(id);
        if (el) el.disabled = !!disabled;
      });
    };
    if (!avail) {
      statusEl.textContent = (sync && sync.error) ? sync.error : "同步模块不可用";
      $("syncEndpoint").textContent = "—";
      $("syncRecvTag").textContent = "不可用";
      $("syncRecvHint").textContent = (sync && sync.error) || "当前运行环境未启用局域网同步。";
      $("syncRecvStats").innerHTML = "";
      $("syncTargets").innerHTML = "";
      $("syncReceived").innerHTML = "";
      $("syncReceivedSummary").textContent = "—";
      $("syncPushSummary").textContent = "—";
      syncTargetsRenderKey = "";
      syncReceivedRenderKey = "";
      syncRecvStatsRenderKey = "";
      syncCandRenderKey = "";
      toggleControls(true);
      return;
    }
    toggleControls(syncControlsBusy);
    const recv = sync.receive || {};
    const targets = Array.isArray(sync.targets) ? sync.targets : [];
    const received = Array.isArray(sync.synced_devices) ? sync.synced_devices : [];
    const auto = !!sync.auto;
    const interval = Number(sync.interval || 5);

    let status = auto ? `自动上传开启 · 每 ${num(interval, 0)} 秒` : "自动上传关闭 · 手动上传";
    if (targets.length) status += ` · ${targets.length} 个目标`;
    if (received.length) status += ` · 已接收 ${received.length} 台`;
    statusEl.textContent = status;

    // ---- 本机接收地址
    $("syncEndpoint").textContent = recv.url || "—";
    const tag = $("syncRecvTag");
    tag.textContent = recv.reachable ? "局域网可接收" : "仅本机可访问";
    tag.classList.toggle("ok", !!recv.reachable);
    tag.classList.toggle("manual", !recv.reachable);
    $("syncRecvHint").textContent = recv.hint || "";
    const lastR = sync.last_receive;
    const lastText = lastR && (lastR.ts || lastR.name)
      ? `最后接收：${lastR.name || "设备"} ${num(lastR.power_w, 1)}W（${fmtTime(lastR.ts)}）`
      : "尚未收到其他设备上传";
    const recvStatsHtml =
      `<span>已接收 <b>${Number(sync.received_count || 0)}</b> 台</span>` +
      `<span>累计接收 <b>${Number(sync.receive_total || 0)}</b> 次</span>` +
      `<span>${esc(lastText)}</span>`;
    if (recvStatsHtml !== syncRecvStatsRenderKey) {
      syncRecvStatsRenderKey = recvStatsHtml;
      $("syncRecvStats").innerHTML = recvStatsHtml;
    }

    // ---- 上传目标
    const lastP = sync.last_push;
    $("syncPushSummary").textContent = lastP
      ? `上次上传 ${fmtTime(lastP.ts)} · ${Number(lastP.pushed || 0)}/${Number(lastP.total || 0)} 成功`
      : "尚未上传";
    let targetsHtml;
    if (!targets.length) {
      targetsHtml = '<div class="sync-empty">还没有上传目标。输入电脑端地址（默认端口 8765），或点「检测局域网」自动发现。</div>';
    } else {
      targetsHtml = targets.map((t) => (
        `<div class="sync-target"><div><b>${esc(t.name || t.address)}</b>` +
        `<small>${esc(t.url || t.address)}</small></div>` +
        `<button class="btn ghost sm" type="button" data-sync-remove="${esc(t.address)}">移除</button></div>`
      )).join("");
    }
    if (targetsHtml !== syncTargetsRenderKey) {
      syncTargetsRenderKey = targetsHtml;
      $("syncTargets").innerHTML = targetsHtml;
    }
    const autoEl = $("syncAuto");
    if (autoEl && document.activeElement !== autoEl) autoEl.checked = auto;
    const intEl = $("syncInterval");
    if (intEl && document.activeElement !== intEl) intEl.value = String(Math.round(interval));
    renderSyncCandidates();

    // ---- 已接收设备
    $("syncReceivedSummary").textContent = received.length
      ? `${received.length} 台 · 在线 ${received.filter((d) => d.online).length} 台`
      : "暂无";
    let receivedHtml;
    if (!received.length) {
      receivedHtml = '<div class="sync-empty">还没有收到上传。在另一台设备（手机 APK / 另一台电脑）的「上传目标」里填本机地址并点「立即上传」即可在此出现。</div>';
    } else {
      receivedHtml = received.map((d) => {
        const tags = (d.online ? '<span class="tag ok-tag">在线</span>' : '<span class="tag">离线</span>') +
          (d.kind === "phone" ? '<span class="tag phone-tag">📱 手机</span>' : "") +
          (d.platform_label ? `<span class="tag">${esc(d.platform_label)}</span>` : "");
        const pw = d.online && d.power_w !== null && d.power_w !== undefined ? `${num(d.power_w, 1)} W` : "—";
        const extra = d.kind === "phone" && d.battery_percent !== null && d.battery_percent !== undefined
          ? ` · 🔋 ${num(d.battery_percent, 0)}%${d.screen_on ? " · 亮屏" : ""}`
          : "";
        return `<div class="sync-recv-row${d.online ? "" : " offline"}">` +
          `<i class="dot ${d.online ? "on" : ""}"></i>` +
          `<div class="sync-recv-main"><b>${esc(d.name || "设备")}${tags}</b>` +
          `<small>${esc(d.ip || "—")}${d.port ? ":" + esc(d.port) : ""} · 最后同步 ${fmtTime((d.last_ok || 0) * 1000)}${d.ttl_sec ? " · 有效期 " + num(d.ttl_sec, 0) + "s" : ""}${extra}</small></div>` +
          `<div class="sync-recv-w">${pw}</div></div>`;
      }).join("");
    }
    if (receivedHtml !== syncReceivedRenderKey) {
      syncReceivedRenderKey = receivedHtml;
      $("syncReceived").innerHTML = receivedHtml;
    }
  }

  async function syncJson(url, options) {
    const res = await fetch(url, Object.assign({ cache: "no-store", headers: { "Content-Type": "application/json" } }, options || {}));
    let data = null;
    try { data = await res.json(); } catch (err) { data = null; }
    if (!data) data = { ok: false, error: `HTTP ${res.status}` };
    return data;
  }

  $("syncTargetAdd") && $("syncTargetAdd").addEventListener("click", async () => {
    const raw = ($("syncTargetInput").value || "").trim();
    if (!raw) { setSyncMsg("请输入接收端地址，例如 192.168.1.10:8765"); return; }
    setSyncMsg("正在添加同步目标…");
    try {
      const data = await syncJson(API + "/sync/targets", { method: "POST", body: JSON.stringify({ address: raw }) });
      if (data.ok) {
        $("syncTargetInput").value = "";
        setSyncMsg(data.existing ? "该目标已在列表中" : `已添加 ${data.target.address}，可点「立即上传」`);
        if (data.sync) renderLanSync(data.sync);
        pollCluster();
      } else {
        setSyncMsg(data.error || "添加目标失败");
      }
    } catch (err) {
      setSyncMsg("添加请求失败，请检查服务是否在运行");
    }
  });

  $("syncDiscoverBtn") && $("syncDiscoverBtn").addEventListener("click", async () => {
    const btn = $("syncDiscoverBtn");
    btn.disabled = true;
    setSyncMsg("正在检测同网段 HomeLens 主机（/24 约需 2~5 秒）…");
    try {
      const data = await syncJson(API + "/sync/discover", { method: "POST", body: JSON.stringify({}) });
      if (data.ok) {
        syncCandidatesData = Array.isArray(data.candidates) ? data.candidates : [];
        syncCandidatesMeta = { done: true, cidr: data.cidr, port: data.port };
        renderSyncCandidates();
        setSyncMsg(syncCandidatesData.length
          ? `发现 ${syncCandidatesData.length} 台主机（扫描 ${data.scanned} 个地址）`
          : `扫描 ${data.scanned} 个地址，未发现可同步的 HomeLens 主机`);
      } else {
        setSyncMsg(data.error || "检测失败");
      }
    } catch (err) {
      setSyncMsg("检测请求失败");
    } finally {
      btn.disabled = false;
    }
  });

  $("syncPushBtn") && $("syncPushBtn").addEventListener("click", async () => {
    const btn = $("syncPushBtn");
    syncControlsBusy = true;
    btn.disabled = true;
    setSyncMsg("正在上传本机功耗数据…");
    try {
      const data = await syncJson(API + "/sync/push", { method: "POST", body: JSON.stringify({}) });
      if (data.sync) renderLanSync(data.sync);
      if (data.ok) {
        setSyncMsg(`上传成功：${Number(data.pushed || 0)}/${Number(data.total || 0)} 个目标已接收（${num((data.results && data.results[0] && data.results[0].latency_ms) || 0, 0)} ms）`);
      } else if (data.partial) {
        const bad = (data.results || []).find((r) => !r.ok);
        setSyncMsg(`部分成功 ${data.pushed}/${data.total}：${bad ? (bad.name + " " + (bad.error || "失败")) : (data.error || "有目标失败")}`);
      } else {
        setSyncMsg(data.error || "上传失败");
      }
      pollCluster();
    } catch (err) {
      setSyncMsg("上传请求失败，请检查服务是否在运行");
    } finally {
      syncControlsBusy = false;
      btn.disabled = false;
    }
  });

  $("syncAuto") && $("syncAuto").addEventListener("change", async (ev) => {
    const on = !!ev.target.checked;
    try {
      const data = await syncJson(API + "/sync/config", { method: "POST", body: JSON.stringify({ auto: on }) });
      if (data.ok) {
        setSyncMsg(on ? "已开启自动上传" : "已关闭自动上传");
        if (data.sync) renderLanSync(data.sync);
      } else {
        ev.target.checked = !on;
        setSyncMsg(data.error || "设置自动上传失败");
      }
    } catch (err) {
      ev.target.checked = !on;
      setSyncMsg("设置请求失败");
    }
  });

  $("syncInterval") && $("syncInterval").addEventListener("change", async (ev) => {
    const value = Number(ev.target.value);
    try {
      const data = await syncJson(API + "/sync/config", { method: "POST", body: JSON.stringify({ interval: value }) });
      if (data.ok) {
        if (data.sync) renderLanSync(data.sync);
        setSyncMsg(`自动上传间隔已设为 ${num(data.sync ? data.sync.interval : value, 0)} 秒`);
      } else {
        setSyncMsg(data.error || "设置间隔失败");
      }
    } catch (err) {
      setSyncMsg("设置请求失败");
    }
  });

  $("syncCopyBtn") && $("syncCopyBtn").addEventListener("click", async () => {
    const text = $("syncEndpoint").textContent || "";
    if (!text || text === "—") return;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(text);
      else {
        const ta = document.createElement("textarea");
        ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
      }
      setSyncMsg("已复制接收地址");
    } catch (err) {
      setSyncMsg("复制失败，请手动选择地址复制");
    }
  });

  $("syncTargets") && $("syncTargets").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-sync-remove]");
    if (!btn) return;
    const address = btn.getAttribute("data-sync-remove");
    btn.disabled = true;
    try {
      const data = await syncJson(API + "/sync/targets", { method: "DELETE", body: JSON.stringify({ address }) });
      if (data.ok) {
        setSyncMsg(`已移除目标 ${address}`);
        if (data.sync) renderLanSync(data.sync);
      } else {
        setSyncMsg(data.error || "移除失败");
      }
      pollCluster();
    } catch (err) {
      setSyncMsg("移除请求失败");
    }
  });

  $("syncCandidates") && $("syncCandidates").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-sync-cand-add]");
    if (!btn) return;
    const address = btn.getAttribute("data-sync-cand-add");
    btn.disabled = true;
    btn.textContent = "添加中…";
    try {
      const data = await syncJson(API + "/sync/targets", { method: "POST", body: JSON.stringify({ address }) });
      if (!data.ok) {
        btn.disabled = false;
        btn.textContent = "重试";
        setSyncMsg(data.error || "添加失败");
        return;
      }
      if (data.sync) renderLanSync(data.sync);
      setSyncMsg(`已添加 ${address}，正在上传本机功耗…`);
      const pushed = await syncJson(API + "/sync/push", { method: "POST", body: JSON.stringify({ address }) });
      if (pushed.sync) renderLanSync(pushed.sync);
      if (pushed.ok) setSyncMsg(`已添加并上传成功：${address}`);
      else setSyncMsg(`已添加 ${address}，但上传失败：${pushed.error || "请检查对方是否允许局域网访问"}`);
      syncCandidatesData = syncCandidatesData.map((c) => c.address === address ? Object.assign({}, c, { already_target: true }) : c);
      renderSyncCandidates();
      pollCluster();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "添加并上传";
      setSyncMsg("添加请求失败");
    }
  });

  function setLanMsg(text) {
    $("lanMsg").textContent = text || "";
  }

  async function pollCluster() {
    try {
      const res = await fetch(API + "/cluster", { cache: "no-store" });
      renderCluster(await res.json());
    } catch (err) {
      $("lanPill").textContent = "局域网 —";
    }
  }

  $("peerAdd").addEventListener("click", async () => {
    const raw = $("peerInput").value.trim();
    if (!raw) return;
    setLanMsg("正在添加…");
    try {
      const res = await fetch(API + "/peers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ address: raw }),
      });
      const data = await res.json();
      if (data.ok) {
        $("peerInput").value = "";
        setLanMsg(`已添加 ${data.peer.ip}:${data.peer.port}，等待首次采样…`);
        pollCluster();
      } else {
        setLanMsg(data.error || "添加失败");
      }
    } catch (err) {
      setLanMsg("请求失败，请检查服务是否在运行");
    }
  });

  $("scanBtn").addEventListener("click", async () => {
    const cidr = $("scanInput").value.trim();
    if (!cidr) {
      setLanMsg("请输入网段，例如 192.168.1.0/24");
      return;
    }
    const btn = $("scanBtn");
    btn.disabled = true;
    setLanMsg(`正在扫描 ${cidr}，/24 网段约需 1~3 秒…`);
    try {
      const res = await fetch(API + "/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cidr }),
      });
      const data = await res.json();
      if (data.ok) {
        setLanMsg(`扫描 ${data.scanned} 个地址，发现 ${data.found.length} 台设备` +
          (data.found.length ? `：${data.found.join("、")}` : "") +
          (data.self_skipped ? "（已跳过本机）" : ""));
        pollCluster();
      } else {
        setLanMsg(data.error || "扫描失败");
      }
    } catch (err) {
      setLanMsg("扫描请求失败");
    } finally {
      btn.disabled = false;
    }
  });

  $("lanRows").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-remove]");
    if (!btn) return;
    const key = btn.getAttribute("data-remove");
    btn.disabled = true;
    try {
      const res = await fetch(API + "/peers", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key }),
      });
      const data = await res.json();
      setLanMsg(data.ok ? "已移除该设备" : "移除失败（设备可能已被移除）");
      pollCluster();
    } catch (err) {
      setLanMsg("移除请求失败");
    }
  });

  /* ---------------------------------------------------------- 渲染 */
  function renderPower(power) {
    const total = Number(power.total_w || 0);
    $("powerTotal").textContent = total.toFixed(1);
    const mode = power.mode || "unavailable";
    const badge = $("powerMode");
    badge.textContent = MODE_TEXT[mode] || mode;
    badge.className = "badge" + (mode === "measured" ? "" : mode === "hybrid" ? " hybrid" : " estimated");
    $("powerNote").textContent = power.note || "";

    const bd = power.breakdown || {};
    const stack = $("powerStack");
    const legend = $("powerLegend");
    stack.innerHTML = "";
    legend.innerHTML = "";
    BREAKDOWN.forEach((item) => {
      const v = Number(bd[item.key] || 0);
      if (v <= 0) return;
      const seg = document.createElement("div");
      seg.className = "seg";
      seg.style.background = item.color;
      seg.style.width = total > 0 ? `${(v / total) * 100}%` : "0%";
      seg.title = `${item.label} ${num(v, 2)} W`;
      stack.appendChild(seg);

      const li = document.createElement("li");
      li.innerHTML = `<i style="background:${item.color}"></i>${item.label}<b>${num(v, 1)} W</b>`;
      legend.appendChild(li);
    });
    if (!legend.children.length) {
      legend.innerHTML = '<li style="grid-column:span 2">暂无可分解的功耗数据</li>';
    }

    const conf = Math.round((power.confidence || 0) * 100);
    $("powerChartSub").textContent = `W · 近 3 分钟 · 置信度 ${conf}%`;
    chartPower.push({ power: total });
  }

  function renderCpu(cpu, procs) {
    const pct = Number(cpu.percent || 0);
    $("cpuPct").textContent = pct.toFixed(0);
    $("cpuRing").style.setProperty("--p", Math.min(100, pct).toFixed(1));
    $("cpuModel").textContent = cpu.model || "—";
    $("cpuFreq").textContent = cpu.freq_mhz ? `${(cpu.freq_mhz / 1000).toFixed(2)} GHz` : "—";
    $("cpuCores").textContent = `${cpu.cores || "—"} / ${cpu.threads || "—"}`;
    $("cpuTemp").textContent = cpu.temp_c ? `${cpu.temp_c} °C` : "—";
    $("cpuLoad").textContent = cpu.load ? cpu.load.map((v) => v.toFixed(2)).join(" / ") : "—";

    const bars = $("coreBars");
    const cores = cpu.per_core || [];
    if (bars.children.length !== cores.length) {
      bars.innerHTML = "";
      cores.forEach(() => bars.appendChild(document.createElement("i")));
    }
    cores.forEach((v, i) => {
      const el = bars.children[i];
      if (el) {
        el.style.setProperty("--h", `${Math.min(100, Math.max(2, v))}%`);
        el.title = `核心 ${i} · ${v}%`;
      }
    });
    if (cores.length) {
      const max = Math.max(...cores);
      $("coreHint").textContent = `${cores.length} 核 · 峰值 ${max}%`;
    }
  }

  function renderMemory(mem, procs) {
    const pct = Number(mem.percent || 0);
    $("memPct").textContent = pct.toFixed(0);
    $("memRing").style.setProperty("--p", Math.min(100, pct).toFixed(1));
    $("memUsed").textContent = `${num(mem.used_gb, 1)} GB`;
    $("memAvail").textContent = `${num(mem.available_gb, 1)} GB`;
    $("memSwap").textContent = mem.swap_total_gb ? `${num(mem.swap_percent, 0)}%` : "未启用";
    $("memSub").textContent = `${num(mem.used_gb, 1)} / ${num(mem.total_gb, 0)} GB`;
    $("memTotalLabel").textContent = `${num(mem.total_gb, 1)} GB`;
    $("memBar").style.width = `${Math.min(100, pct)}%`;
    if (procs) $("procCount").textContent = `${procs.count || 0} 个`;
  }

  function renderBattery(power) {
    const b = power.battery;
    const host = $("battBody");
    const hasBattery = power.battery_present && b && b.percent !== null && b.percent !== undefined;

    let row = $("battRow");
    if (hasBattery) {
      if (!row) {
        row = document.createElement("div");
        row.id = "battRow";
        row.innerHTML =
          '<div class="mini-label"><span id="battLabel">电池</span><span id="battPct">—</span></div>' +
          '<div class="batt-bar"><span id="battFill"></span></div>';
        host.insertBefore(row, host.firstChild);
      }
      const stateMap = { Charging: "充电中", Discharging: "放电中", Full: "已充满", "Not charging": "未充电" };
      $("battLabel").textContent = stateMap[b.state] || b.state || "电池";
      $("battPct").textContent = `${num(b.percent, 0)}%`;
      $("battFill").style.width = `${Math.min(100, b.percent)}%`;
      $("battState").textContent = `${num(b.percent, 0)}% · ${stateMap[b.state] || b.state || ""}`;
      if (b.watts) $("battState").textContent += ` · ${num(b.watts, 1)}W`;
    } else {
      if (row) row.remove();
      $("battState").textContent = "无电池 / 桌面供电";
    }

    $("sessionWh").textContent = `${num(power.session_wh, 2)} Wh`;
    $("todayWh").textContent = `${num(power.today_wh, 2)} Wh`;
    $("todayCost").textContent = `¥ ${num(power.today_cost, 3)}`;
    $("runtime").textContent = power.runtime_min ? minutesLabel(power.runtime_min) : "—";
    $("lifeWh").textContent = `${num(power.lifetime_wh, 2)} Wh`;
  }

  function renderGpu(gpu) {
    const host = $("gpu");
    $("gpuSource").textContent = gpu.source || "";
    if (!gpu.available || !(gpu.gpus || []).length) {
      const hint = gpu.hint === false ? "" : "<br />可安装 nvidia-smi 或使用独显机型获得 GPU 功耗。";
      host.innerHTML = `<p class="empty">${gpu.note || "未检测到可读取的 GPU 接口"}${hint}</p>`;
      return;
    }
    host.innerHTML = "";
    gpu.gpus.slice(0, 2).forEach((g) => {
      const util = g.util_percent;
      const div = document.createElement("div");
      div.className = "row";
      div.style.flexDirection = "column";
      div.style.alignItems = "stretch";
      div.style.gap = "7px";
      div.innerHTML =
        `<div style="display:flex;justify-content:space-between;gap:8px">
           <span class="name" title="${g.name}">${g.name}</span>
           <span class="val">${util !== null && util !== undefined ? util + "%" : "—"}</span>
         </div>
         <div class="bar"><span style="width:${util || 0}%;background:linear-gradient(90deg,#b690ff,#6cb8ff)"></span></div>
         <div style="display:flex;justify-content:space-between;font-size:11px;color:#8697ab">
           <span>显存 ${g.mem_used_mb ? `${(g.mem_used_mb / 1024).toFixed(1)}/${(g.mem_total_mb / 1024).toFixed(1)} GB` : "—"}</span>
           <span>${g.temp_c ? g.temp_c + " °C" : ""} ${g.power_w ? " · " + g.power_w + " W" : ""}</span>
         </div>`;
      host.appendChild(div);
    });
  }

  function renderDisk(disk) {
    $("diskIO").textContent = `R ${num(disk.read_mbps, 1)} / W ${num(disk.write_mbps, 1)} MB/s`;
    const host = $("disk");
    host.innerHTML = "";
    const parts = (disk.partitions || []).slice(0, 4);
    if (!parts.length) {
      host.innerHTML = '<p class="empty">未获取到分区信息</p>';
      return;
    }
    parts.forEach((p) => {
      const div = document.createElement("div");
      div.className = "row";
      div.innerHTML =
        `<span class="name" title="${p.mount}">${p.mount}</span>
         <span class="bar"><span style="width:${p.percent}%"></span></span>
         <span class="val">${num(p.used_gb, 0)} / ${num(p.total_gb, 0)} GB</span>`;
      host.appendChild(div);
    });
  }

  function renderNet(net) {
    $("netIO").textContent = `↓ ${num(net.down_mbps, 2)} / ↑ ${num(net.up_mbps, 2)} MB/s`;
    const host = $("net");
    host.innerHTML = "";
    (net.interfaces || []).slice(0, 4).forEach((nic) => {
      const div = document.createElement("div");
      div.className = "row";
      div.innerHTML = `<span class="name">${nic.name}</span>
        <span class="val">↓ ${num(nic.recv_gb, 1)} GB · ↑ ${num(nic.sent_gb, 1)} GB</span>`;
      host.appendChild(div);
    });
    if (!host.children.length) host.innerHTML = '<p class="empty">未检测到活动网卡</p>';
    chartNet.push({ down: net.down_mbps || 0, up: net.up_mbps || 0 });
  }

  function renderThermal(th) {
    const host = $("thermal");
    $("thermalMax").textContent = th.max_temp_c ? `${th.max_temp_c} °C` : "无传感器";
    host.innerHTML = "";
    (th.temps || []).slice(0, 4).forEach((t) => {
      const div = document.createElement("div");
      div.className = "row";
      div.innerHTML = `<span class="name">${t.label}</span><span class="val">${t.current} °C</span>`;
      host.appendChild(div);
    });
    (th.fans || []).slice(0, 2).forEach((f) => {
      const div = document.createElement("div");
      div.className = "row";
      div.innerHTML = `<span class="name">风扇 ${f.label}</span><span class="val">${f.rpm} RPM</span>`;
      host.appendChild(div);
    });
    if (!host.children.length) host.innerHTML = '<p class="empty">该平台未开放温度/风扇接口</p>';
  }

  function renderProcs(procs) {
    if (!procs) return;
    const fill = (tableId, rows, valueFn) => {
      const tbody = $(tableId).querySelector("tbody");
      tbody.innerHTML = "";
      (rows || []).slice(0, 7).forEach((p) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td class="pid">${p.pid}</td><td title="${p.name}">${p.name}</td><td>${valueFn(p)}</td>`;
        tbody.appendChild(tr);
      });
    };
    fill("topCpu", procs.top_cpu, (p) => `${num(p.cpu, 1)}%`);
    fill("topMem", procs.top_mem, (p) => `${num(p.rss_mb, 0)} MB`);
  }

  function renderHost(payload) {
    const host = payload.host || {};
    $("hostLine").textContent =
      `${host.name || "本机"} · ${host.platform || ""} ${host.release || ""} · 已运行 ${duration(payload.uptime_s)}`;
    $("uptimePill").textContent = `运行 ${duration(payload.agent_uptime_s)}`;
  }

  /* ---------------------------------------------------------- 数据流 */
  let lastPayload = null;

  function apply(payload) {
    lastPayload = payload;
    try {
      renderPower(payload.power || {});
      renderCpu(payload.cpu || {}, payload.processes);
      renderMemory(payload.memory || {}, payload.processes);
      renderBattery(payload.power || {});
      renderGpu(payload.gpu || {});
      renderDisk(payload.disk || {});
      renderNet(payload.network || {});
      renderThermal(payload.thermal || {});
      renderProcs(payload.processes);
      renderHost(payload);

      const gpuList = (payload.gpu && payload.gpu.gpus) || [];
      const gpu0 = gpuList[0] || {};
      chartLoad.push({
        cpu: (payload.cpu || {}).percent,
        gpu: gpu0.util_percent,
        mem: (payload.memory || {}).percent,
      });
    } catch (err) {
      console.error("render error", err);
    }
  }

  function setConn(state, text) {
    const el = $("conn");
    el.className = "conn " + state;
    el.querySelector("span").textContent = text;
  }

  function connect() {
    const es = new EventSource(API + "/stream");
    es.onopen = () => setConn("live", "实时");
    es.onmessage = (ev) => {
      try {
        apply(JSON.parse(ev.data));
      } catch (err) {
        console.warn("bad payload", err);
      }
    };
    es.onerror = () => {
      setConn("down", "重连中");
    };
    return es;
  }

  async function loadInfo() {
    try {
      const res = await fetch(API + "/info");
      const info = await res.json();
      $("platformPill").textContent = info.platform_label || info.platform;
      const fidelityMap = { measured: "功耗·实测", hybrid: "功耗·半实测", estimated: "功耗·估算" };
      const pill = $("fidelityPill");
      pill.textContent = fidelityMap[info.fidelity] || "功耗·未知";
      pill.className = "pill " + (info.fidelity === "estimated" ? "warn" : "accent");
      $("verLabel").textContent = "v" + (info.version || "0.1.0") + (info.embedded ? " · 内嵌" : "");
      const sel = $("intervalSel");
      const current = String(info.interval || 1);
      if ([...sel.options].some((o) => o.value === current)) sel.value = current;
    } catch (err) {
      console.warn("info failed", err);
    }
  }

  $("intervalSel").addEventListener("change", async (e) => {
    try {
      await fetch(API + "/interval", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ interval: Number(e.target.value) }),
      });
    } catch (err) {
      console.warn(err);
    }
  });

  /* ---------------------------------------------------------- Android 原生桥接模式 */
  // APK 内由 JavaScriptInterface 注入 window.PowerLensNative.snapshot()，不走 HTTP / SSE
  const nativeHistory = [];

  function nativeCluster(payload) {
    const pw = payload.power || {};
    const cpu = payload.cpu || {};
    const mem = payload.memory || {};
    const net = payload.network || {};
    const host = payload.host || {};
    const total = Number(pw.total_w || 0);
    const temps = [cpu.temp_c, (payload.thermal || {}).max_temp_c].filter((v) => typeof v === "number");
    const temp = temps.length ? Math.max(...temps) : null;
    const device = {
      key: "self", node_id: "android", name: host.name || "Android 设备", ip: "本机", port: 0,
      platform: "android", platform_label: "Android", version: host.version || "",
      is_self: true, manual: false, online: true, error: null,
      power_w: pw.total_w, power_mode: pw.mode, cpu_percent: cpu.percent,
      mem_percent: mem.percent, mem_used_gb: mem.used_gb, mem_total_gb: mem.total_gb,
      temp_c: temp, today_wh: pw.today_wh, net_down_mbps: net.down_mbps, net_up_mbps: net.up_mbps,
    };
    const byMode = { measured: 0, hybrid: 0, estimated: 0 };
    if (pw.mode in byMode) byMode[pw.mode] = total;
    const summary = {
      devices_total: 1, devices_online: 1, power_total_w: total, power_by_mode: byMode,
      power_estimated_devices: pw.mode === "estimated" ? 1 : 0,
      avg_cpu_percent: cpu.percent, max_cpu_percent: cpu.percent,
      mem_used_gb: mem.used_gb, mem_total_gb: mem.total_gb, mem_percent: mem.percent,
      net_down_mbps: net.down_mbps || 0, net_up_mbps: net.up_mbps || 0,
      today_wh: pw.today_wh || 0, today_cost: pw.today_cost || 0, max_temp_c: temp,
      platforms: { Android: 1 },
    };
    return { enabled: true, native: true, devices: [device], summary, history: nativeHistory.slice() };
  }

  function startNativeMode() {
    setConn("ok", "本机采集中");
    $("intervalSel").style.display = "none";
    $("platformPill").textContent = "Android";
    $("verLabel").textContent = "v0.1.0 · APK";
    const h2 = document.querySelector("#lanCard h2");
    if (h2) h2.textContent = "本机功耗与性能总览";
    const chartLabel = document.querySelector(".lan-chart .mini-label span");
    if (chartLabel) chartLabel.textContent = "本机功耗趋势";
    const fidelityMap = { measured: "功耗·实测", hybrid: "功耗·半实测", estimated: "功耗·估算" };
    let failures = 0;

    const tick = () => {
      try {
        const payload = JSON.parse(window.PowerLensNative.snapshot());
        if (!payload || !payload.power) return;
        apply(payload);
        nativeHistory.push({ ts: payload.ts, power: Number(payload.power.total_w || 0) });
        while (nativeHistory.length > MAX_POINTS) nativeHistory.shift();
        renderCluster(nativeCluster(payload));

        const fp = $("fidelityPill");
        fp.textContent = fidelityMap[payload.power.mode] || "功耗·未知";
        fp.className = "pill " + (payload.power.mode === "estimated" ? "warn" : "accent");
      } catch (err) {
        failures += 1;
        if (failures === 1) console.error("native snapshot failed", err);
      }
    };
    tick();
    setInterval(tick, 1000);
  }

  window.HomeLensPower = {
    refresh() { pollCluster(); loadInfo(); },
    apiBase: API,
  };

  if (typeof window.PowerLensNative !== "undefined" && window.PowerLensNative && typeof window.PowerLensNative.snapshot === "function") {
    startNativeMode();
  } else {
    pollCluster();
    setInterval(pollCluster, 2000);

    // 首屏先用一次性接口填充，避免 SSE 首帧延迟留白
    fetch(API + "/snapshot")
      .then((r) => r.json())
      .then((p) => { if (p && !p.error) apply(p); })
      .catch(() => {})
      .finally(() => {
        loadInfo();
        connect();
      });
  }
})();
