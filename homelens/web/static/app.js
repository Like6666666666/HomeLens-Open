import * as THREE from 'three';
import { OrbitControls } from '/static/vendor/three/controls/OrbitControls.js';
import { GLTFLoader } from '/static/vendor/three/loaders/GLTFLoader.js';
import { createFishMascot } from '/static/fish3d.js';

/* ============================================================ helpers */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtNum = (v) => (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) ? '—' : (Math.round(Number(v) * 100) / 100).toString();
const fmtSize = (bytes) => { const n = Number(bytes) || 0; return n >= 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; };
const fmtTime = (ts) => { if (!ts) return ''; const d = new Date(ts * 1000); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`; };

const CATEGORY_ICON = { light: '💡', climate: '❄️', curtain: '🪟', switch: '🔘', plug: '🔌', sensor: '🌡️', lock: '🔒', purifier: '🌬️', appliance: '🧊', media: '📺', vacuum: '🤖', computer: '💻', phone: '📱', gateway: '📡', other: '📦' };
const CATEGORY_LABEL = { light: '灯光', climate: '空调 / 温控', curtain: '窗帘', switch: '开关', plug: '插座', sensor: '传感器', lock: '门锁', purifier: '净化器', appliance: '家电', media: '影音', vacuum: '扫地机', computer: '电脑 / 节点', phone: '手机', gateway: '网关', other: '其他' };
const OBJECT_ICON = { sofa: '🛋️', bed: '🛏️', table: '🪑', coffee_table: '☕', chair: '🪑', tv: '📺', ac: '❄️', fridge: '🧊', lamp: '💡', wardrobe: '🚪', sink: '🚰', toilet: '🚽', shower: '🚿', counter: '🍳', nightstand: '🗄️', desk: '🖥️', plant: '🪴', washing_machine: '🧺', water_heater: '♨️', bookshelf: '📚', default: '📦' };
const OBJECT_LABEL = { sofa: '沙发', bed: '床', table: '桌子', coffee_table: '茶几', chair: '椅子', tv: '电视', ac: '空调', fridge: '冰箱', lamp: '灯具', wardrobe: '衣柜', sink: '水槽', toilet: '马桶', shower: '淋浴', counter: '橱柜台面', nightstand: '床头柜', desk: '书桌', plant: '绿植', washing_machine: '洗衣机', water_heater: '热水器', bookshelf: '书架', default: '物品' };
const objIcon = (cat) => OBJECT_ICON[cat] || OBJECT_ICON.default;
const objLabel = (cat) => OBJECT_LABEL[cat] || cat || '物品';
const PLATFORM_ICON = { demo: '🧪', ha: '🏠', haier: '🌀', powerlens: '📊' };
const PROVIDER_ICON = { builtin: '🧱', mock_mcp: '🧪', custom_mcp: '🔗' };
const SOURCE_LABEL = { detected: '视觉识别', generated: 'AI 生成', library: '模型库', manual: '手动添加', demo: '示例数据', scan: '3D 扫描', video: '视频识别' };
const STATUS_LABEL = { connected: '已连接', error: '异常', disabled: '未启用', connecting: '连接中' };
const STEP_LABEL = { queued: '排队中', preparing: '准备中', probing: '解析输入', extracting_frames: '抽取视频关键帧', analyzing: 'AI 理解户型', generating_objects: '生成物品模型', packaging: '打包资产包', validating: '校验 house_v1', done: '已完成', failed: '失败' };
const ENUM_LABELS = {
  hvac_mode: { off: '关闭', cool: '制冷', heat: '制热', auto: '自动', dry: '除湿', fan: '送风' },
  fan_speed: { auto: '自动', low: '低', medium: '中', high: '高' },
  mode: { auto: '自动', manual: '手动', cleaning: '清扫中', docked: '回充', eco: '节能', sleep: '睡眠', boost: '强劲' },
};
const enumLabel = (cap, v) => (ENUM_LABELS[cap] && ENUM_LABELS[cap][v]) || v;

const state = {
  tab: 'dashboard', capabilities: {}, categories: CATEGORY_LABEL,
  platforms: [], devices: [], summary: null, duplicates: [], house: null,
  providers: [], jobs: [], online: false,
  selectedItemId: null, roomFilter: 'all', onlyBound: false, showLabels: true,
  focus: null,               // 3D 聚焦状态：{ type:'device'|'item', key, itemId, roomId, level:'room'|'device' }
  selectedDeviceKey: null,   // 侧栏设备详情当前设备
  twinSideTab: 'items',      // 3D 全屋侧栏页签：'items' 物品 / 'devices' 设备与能耗 / 'fish' DeepSeek 大肥鱼
  pcCluster: null,           // PowerLens 局域网集群（含本机电脑、手机节点与其它电脑节点）
  fish: null,                // DeepSeek 大肥鱼状态机快照（GET /api/fish/state）
  devFilters: { search: '', platform: 'all', category: 'all' },
  studio: { kind: 'demo', provider: 'builtin', scanPayload: null, scanName: '', videoFile: null, videoName: '', currentJob: null, watchingJobId: null },
  busy: {},
};

function toast(msg, kind = '') {
  const wrap = $('#toast-wrap');
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; setTimeout(() => el.remove(), 300); }, 3200);
}

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: { ...(opts.headers || {}) } };
  if (opts.json !== undefined) { init.body = JSON.stringify(opts.json); init.headers['Content-Type'] = 'application/json'; }
  if (opts.body !== undefined) init.body = opts.body;
  let res;
  try { res = await fetch(path, init); } catch (e) { throw new Error('无法连接 HomeLens 服务'); }
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { error: text || '响应解析失败' }; }
  if (!res.ok) { const err = new Error(data.error || `请求失败（HTTP ${res.status}）`); err.data = data; throw err; }
  return data;
}

function showBusy(btn, busy, label) {
  if (!btn) return;
  if (busy) { btn.dataset.oldLabel = btn.textContent; btn.disabled = true; btn.textContent = label || '处理中…'; }
  else { btn.disabled = false; if (btn.dataset.oldLabel) btn.textContent = btn.dataset.oldLabel; }
}

/* ============================================================ data refresh */
let refreshTimer = null;
const pending = { devices: new Set(), platforms: false, house: false, providers: false, jobs: false };

// 触摸期间暂停会整块重绘 innerHTML 的定时刷新，避免手指还没抬起按钮就被替换导致「点不动」（手机端）
let touchBusy = false;
let touchBusyTimer = null;
function markTouchBusy(ms) {
  touchBusy = true;
  clearTimeout(touchBusyTimer);
  touchBusyTimer = setTimeout(() => { touchBusy = false; }, ms);
}
document.addEventListener('pointerdown', (e) => { if (e.pointerType && e.pointerType !== 'mouse') markTouchBusy(1500); }, true);
document.addEventListener('pointerup', (e) => { if (e.pointerType && e.pointerType !== 'mouse') markTouchBusy(350); }, true);
document.addEventListener('pointercancel', () => markTouchBusy(80), true);

function setDashPcLocate(key) {
  const btn = $('#dash-pc-locate'); if (!btn) return;
  if (key) { btn.dataset.locatePc = key; btn.style.display = ''; }
  else { delete btn.dataset.locatePc; btn.style.display = 'none'; }
}

function scheduleRefresh(type, data) {
  if (type === 'devices_changed') pending.devices.add((data && data.reason) || 'poll');
  else if (type === 'platforms_changed') pending.platforms = true;
  else if (type === 'house_changed') pending.house = true;
  else if (type === 'providers_changed') pending.providers = true;
  else if (type === 'job_updated') pending.jobs = true;
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(flushRefresh, 120);
}

async function flushRefresh() {
  const reasons = Array.from(pending.devices);
  const hasDevices = reasons.length > 0;
  const fullDevices = reasons.some((r) => r !== 'poll');
  const jobs = { platforms: pending.platforms, house: pending.house, providers: pending.providers, jobs: pending.jobs };
  pending.devices.clear(); pending.platforms = pending.house = pending.providers = pending.jobs = false;
  try {
    if (jobs.platforms) await refreshPlatforms();
    if (hasDevices) await refreshDevices(fullDevices, reasons.join(','));
    if (jobs.house) await refreshHouse();
    else if (hasDevices && reasons.includes('control')) await refreshHouse();
    if (jobs.providers) await refreshProviders();
    if (jobs.jobs) { await refreshJobs(); syncCurrentJobFromList(); }
  } catch (e) { /* 页面级错误由各自 refresh 的 catch 提示，这里静默重试 */ }
}

async function refreshPlatforms() {
  try { const d = await api('/api/platforms'); state.platforms = d.platforms || []; } catch (e) { state.platforms = state.platforms || []; }
  renderTopChips();
  if (state.tab === 'dashboard') renderDashboard();
  if (state.tab === 'access') renderAccess();
}

async function refreshDevices(full = true, reason = '') {
  try {
    const d = await api('/api/devices');
    state.devices = d.devices || []; state.summary = d.summary || null; state.duplicates = d.duplicates || [];
  } catch (e) { /* keep old */ }
  renderTopChips();
  if (state.tab === 'devices') {
    if (full) renderDevices();
    else { syncDeviceControls($('#devices-grid')); }
  }
  if (state.tab === 'dashboard' && full) renderDashboard();
  if (state.tab === 'twin' && state.house) {
    if (full) renderTwinSide();
    else { syncDeviceControls($('#twin-side')); updateItemDetailLive(); updateDeviceDetailLive(); updateTwinDeviceListLive(); }
    syncDeviceMarkers();
    refreshFishState();
  }
}

async function refreshHouse() {
  let house = null;
  try { const d = await api('/api/house'); house = d.house || null; } catch (e) { house = state.house; }
  const prevId = state.house && state.house.id;
  state.house = house;
  if (prevId && house && prevId !== house.id) { state.focus = null; state.selectedDeviceKey = null; }
  if (!house) { state.selectedItemId = null; state.roomFilter = 'all'; state.focus = null; state.selectedDeviceKey = null; }
  else {
    if (state.selectedItemId && !house.items.some((it) => it.id === state.selectedItemId)) state.selectedItemId = null;
    if (state.roomFilter !== 'all' && !house.rooms.some((r) => r.id === state.roomFilter)) state.roomFilter = 'all';
    if (state.focus && (!state.focus.roomId || !house.rooms.some((r) => r.id === state.focus.roomId))) { state.focus = null; state.selectedDeviceKey = null; }
  }
  renderTopChips();
  if (state.tab === 'dashboard') renderDashboard();
  if (state.tab === 'twin') {
    if (!house || prevId !== house.id || sceneHouseId !== house.id) {
      await buildScene(house);
    } else {
      applySceneFilter();
      syncDeviceMarkers();
      syncFish(true);
      updateSelectionBox();
    }
    updateFishHud();
    renderTwinSide();
  } else if (state.tab === 'studio') {
    renderStudio();
  }
}

async function refreshProviders() {
  try { const d = await api('/api/ai/providers'); state.providers = d.providers || []; } catch (e) { /* keep */ }
  if (!state.providers.some((p) => p.id === state.studio.provider && p.enabled)) {
    const first = state.providers.find((p) => p.enabled);
    state.studio.provider = first ? first.id : '';
  }
  if (state.tab === 'access') renderAccess();
  if (state.tab === 'studio') renderStudio();
}

async function refreshJobs() {
  try { const d = await api('/api/ai/jobs'); state.jobs = d.jobs || []; } catch (e) { /* keep */ }
  if (state.tab === 'studio') renderJobsList();
}

function syncCurrentJobFromList() {
  const cur = state.studio.currentJob;
  if (!cur) return;
  const fresh = state.jobs.find((j) => j.id === cur.id);
  if (fresh) { state.studio.currentJob = fresh; if (state.tab === 'studio' && !state.studio.watchingJobId) renderJobPanel(); }
}

function renderTopChips() {
  const enabled = (state.platforms || []).filter((p) => p.enabled);
  const connected = enabled.filter((p) => p.status === 'connected').length;
  const pill = $('#global-status'); const txt = $('#global-status-text');
  if (!enabled.length) { pill.className = 'pill warn'; txt.textContent = '零平台模式 · 本地可用'; }
  else if (connected === enabled.length) { pill.className = 'pill ok'; txt.textContent = `${connected} 个平台已连接`; }
  else { pill.className = 'pill warn'; txt.textContent = `${connected}/${enabled.length} 个平台已连接`; }
  const hc = $('#house-chip');
  if (state.house) { hc.textContent = `🏠 ${state.house.name}`; hc.className = 'chip accent'; }
  else { hc.textContent = '未导入户型'; hc.className = 'chip'; }
  const pc = $('#plat-chip');
  if (!enabled.length) { pc.textContent = '0 个平台接入 · 纯本地模式'; }
  else { pc.textContent = `${enabled.length} 个平台接入 · ${state.devices.length} 台设备`; }
}

/* ============================================================ navigation */
const TAB_META = {
  dashboard: ['总览', '全屋状态一目了然'],
  twin: ['3D 全屋', '1:1 数字孪生 · 点击物品绑定并控制设备'],
  devices: ['设备', '跨平台统一物模型 · 实时状态与控制'],
  power: ['功耗 / 性能', '内嵌 PowerLens · 本机实时功耗、整机性能与局域网设备聚合'],
  access: ['接入中心', '模块化平台接入 · 零接入 / 单平台 / 多平台自由组合'],
  studio: ['3D 生成', '3D 扫描 / 走位视频 → 外部 3D AI MCP → house_v1 资产包 → 导入'],
};

function switchTab(tab) {
  if (!TAB_META[tab]) return;
  state.tab = tab;
  $$('#nav button').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  $$('.page').forEach((p) => p.classList.toggle('active', p.id === 'page-' + tab));
  $('#page-title').textContent = TAB_META[tab][0];
  $('#page-sub').textContent = TAB_META[tab][1];
  if (tab === 'dashboard') renderDashboard();
  if (tab === 'twin') {
    ensureThree(); renderTwinSide(); scheduleResize(); applySceneFilter(); updateFishHud();
    if (!state.house || sceneHouseId !== state.house.id) buildScene(state.house);
    else {
      syncFish(true);
      if (state.focus && state.focus.level) requestAnimationFrame(() => applyFocusVisuals(true));
    }
    refreshFishState();
    refreshPcCluster().then(() => {
      if (state.tab !== 'twin') return;
      syncDeviceMarkers(); updateDeviceDetailLive(); updateTwinDeviceListLive();
      if (state.twinSideTab === 'devices') renderTwinSide();
    });
  }
  if (tab === 'devices') renderDevices();
  if (tab === 'power') {
    // 内嵌 PowerLens 面板：切到页签时立刻刷新一次，并让隐藏期间宽度为 0 的 Canvas 重新测量重绘
    if (window.HomeLensPower && typeof window.HomeLensPower.refresh === 'function') window.HomeLensPower.refresh();
    refreshPcCluster();
    requestAnimationFrame(() => window.dispatchEvent(new Event('resize')));
    setTimeout(() => window.dispatchEvent(new Event('resize')), 150);
  }
  if (tab === 'access') renderAccess();
  if (tab === 'studio') renderStudio();
}

/* ============================================================ 总览 · 电脑功耗卡片（内嵌 PowerLens） */
const POWER_MODE_LABEL = { measured: '实测', hybrid: '半实测', estimated: '模型估算', unavailable: '不可用' };
async function refreshPcCard() {
  const box = $('#dash-pc');
  if (!box) return;
  if (touchBusy) return;
  try {
    const c = await api('/api/powerlens/cluster');
    renderDashPhone(c);
    const devices = c.devices || [];
    const computers = devices.filter((d) => d.kind !== 'phone' && d.platform !== 'android' && d.platform !== 'ios' && d.platform !== 'harmonyos');
    const self = computers.find((d) => d.is_self) || computers[0] || devices.find((d) => d.is_self) || devices[0];
    const sum = c.summary || {};
    if (!self || self.power_w === null || self.power_w === undefined) {
      setDashPcLocate('');
      box.innerHTML = '<div class="hint">本机采样尚未就绪，稍候自动刷新…</div>';
      return;
    }
    const isPhoneSelf = self.kind === 'phone';
    const mode = POWER_MODE_LABEL[self.power_mode] || self.power_mode || '—';
    const modeCls = self.power_mode === 'estimated' ? 'warn' : self.power_mode === 'unavailable' ? '' : 'ok';
    const peers = devices.filter((d) => !d.is_self && d.online).length;
    const locateKey = self.is_self ? 'self' : String(self.key || self.node_id || '');
    setDashPcLocate(locateKey);
    box.innerHTML = `
      <div class="pc-main">
        <div>
          <div class="pc-k">${isPhoneSelf ? '本机手机实时功耗' : '本机实时功耗'}</div>
          <div class="pc-w"><b>${fmtNum(self.power_w)}</b><small>W</small><span class="badge ${modeCls}">${esc(mode)}</span></div>
        </div>
        <div class="pc-metrics">
          <div><span>CPU</span><b>${self.cpu_percent == null ? '—' : fmtNum(self.cpu_percent) + '%'}</b></div>
          <div><span>内存</span><b>${self.mem_percent == null ? '—' : fmtNum(self.mem_percent) + '%'}</b></div>
          <div><span>温度</span><b>${self.temp_c == null ? '—' : fmtNum(self.temp_c) + '℃'}</b></div>
        </div>
      </div>
      <div class="pc-sub">${esc(self.name || '本机')} · ${esc(self.platform_label || self.platform || '')}${self.today_wh != null ? ' · 今日 ' + fmtNum(self.today_wh) + ' Wh' : ''}</div>
      <div class="pc-lan">🌐 局域网 ${sum.devices_online || 1} 台在线${peers ? `（其它节点 ${peers} 台）` : ''} · 全域总功耗 <b>${fmtNum(sum.power_total_w != null ? sum.power_total_w : self.power_w)} W</b>${sum.avg_cpu_percent != null ? ' · 平均 CPU ' + fmtNum(sum.avg_cpu_percent) + '%' : ''}</div>`;
  } catch (err) {
    setDashPcLocate('');
    box.innerHTML = '<div class="hint">内置 PowerLens 不可用或正在启动…</div>';
  }
}

/* 总览 · 手机功耗总耗电卡片 */
function renderDashPhone(c) {
  const box = $('#dash-phone'); if (!box) return;
  const ph = (c && c.summary && c.summary.phone) || { devices_total: 0, devices_online: 0, power_total_w: 0, today_wh: 0, today_cost: 0, battery_percent: null, charging_count: 0, screen_on_count: 0, phones: [] };
  const phones = Array.isArray(ph.phones) ? ph.phones : [];
  const online = phones.filter((p) => p.online);
  if (!phones.length) {
    box.innerHTML = `<div class="hint" style="margin:0">还没有发现手机节点。把 HomeLens 装到 Android 手机并接入同一 Wi-Fi 后，这里会汇总手机总功率、今日耗电与电费、电量 / 充电 / 亮屏状态。</div>
      <div class="phone-empty-hint">🛠 预览演示：设置环境变量 <code>HOMELENS_DEMO_PHONE=1</code> 后重启 HomeLens。</div>`;
    return;
  }
  const pct = ph.battery_percent;
  const hasPct = pct !== null && pct !== undefined;
  box.innerHTML = `
    <div class="pc-main">
      <div>
        <div class="pc-k">手机总功耗</div>
        <div class="pc-w"><b>${fmtNum(ph.power_total_w)}</b><small>W</small><span class="badge ${online.length ? 'ok' : ''}">${online.length} / ${phones.length} 台在线</span></div>
      </div>
      <div class="pc-metrics">
        <div><span>今日总耗电</span><b>${fmtNum(ph.today_wh)} Wh</b></div>
        <div><span>今日电费</span><b>¥ ${fmtNum(ph.today_cost)}</b></div>
        <div><span>平均电量</span><b>${hasPct ? fmtNum(pct) + '%' : '—'}</b></div>
      </div>
    </div>
    ${hasPct ? `<div class="phone-batt-strip dash"><span>${ph.charging_count ? '⚡' : '🔋'} 平均电量</span><div class="batt-bar"><span style="width:${Math.max(0, Math.min(100, Number(pct)))}%"></span></div><b>${fmtNum(pct)}%</b><em>充电中 ${Number(ph.charging_count || 0)} 台 · 亮屏 ${Number(ph.screen_on_count || 0)} 台</em></div>` : ''}
    <div class="dash-phone-list">${phones.slice(0, 4).map((p) => {
      const bp = p.battery_percent;
      const charging = p.battery_charging || p.battery_state === 'Charging' || p.battery_state === 'Full';
      return `<div class="dash-phone-row"><span class="dph-ico">📱</span><span class="dph-name">${esc(p.name || '手机节点')}${p.demo ? '<span class="tag demo-tag">演示</span>' : ''}${p.online ? '' : '<span class="tag">离线</span>'}</span><span class="dph-pw">${p.online ? fmtNum(p.power_w) + ' W' : '—'}</span><span class="dph-batt">${bp != null ? (charging ? '⚡' : '') + fmtNum(bp) + '%' : '—'}</span><span class="dph-wh">${p.online ? fmtNum(p.today_wh) + ' Wh' : ''}</span></div>`;
    }).join('')}</div>
    <div class="pc-sub">Android / 鸿蒙 / iOS 手机节点 · 实时汇总总功率、今日耗电与电费 · 设置页可查看完整列表</div>`;
}

/* ============================================================ dashboard */
function renderDashboard() {
  const s = state.summary || { total: 0, online: 0, platforms_enabled: [], power_w_total: 0, power_sources: 0, by_category: {} };
  const enabled = state.platforms.filter((p) => p.enabled);
  const connected = enabled.filter((p) => p.status === 'connected');
  const h = state.house;
  $('#dash-stats').innerHTML = `
    <div class="stat teal"><div class="s-label">🔌 在线设备</div><div class="s-value">${s.online}<small>/ ${s.total} 台</small></div><div class="s-foot">${enabled.length ? `来自 ${enabled.length} 个已启用平台` : '当前零平台接入：3D 与本地功能照常可用'}</div></div>
    <div class="stat blue"><div class="s-label">🧩 已接入平台</div><div class="s-value">${connected.length}<small>/ ${enabled.length || 0} 已连接</small></div><div class="s-foot">${enabled.length ? enabled.map((p) => esc(p.meta.name)).join('、') : '未接入任何平台'}</div></div>
    <div class="stat amber"><div class="s-label">⚡ 全屋实时功耗</div><div class="s-value">${fmtNum(s.power_w_total)}<small>W</small></div><div class="s-foot">${s.power_sources} 个功耗来源（平台设备 power_w${state.devices.some((d) => d.platform === 'powerlens') ? ' + PowerLens 节点' : ''}）</div></div>
    <div class="stat violet"><div class="s-label">🏠 数字孪生</div><div class="s-value">${h ? h.stats.items : 0}<small>件物品</small></div><div class="s-foot">${h ? `${h.stats.rooms} 个房间 · ${h.stats.area_m2} m² · ${Object.keys(h.bindings || {}).length} 件已绑定` : '尚未导入户型，去「3D 生成」'}</div></div>`;

  // 房间
  const roomsEl = $('#dash-rooms');
  if (!h) {
    roomsEl.innerHTML = `<div class="empty small-empty"><div class="empty-ico">🏠</div><p>还没有 3D 户型。可以一键生成示例户型，或导入 house_v1.zip / 扫描 JSON / 走位视频。</p><button class="btn primary sm" data-goto="studio">去「3D 生成」</button></div>`;
    $('#dash-rooms-sub').textContent = '尚未导入户型';
  } else {
    $('#dash-rooms-sub').textContent = `${h.name} · ${h.stats.area_m2} m² · 来源：${SOURCE_LABEL[h.source] || h.source}`;
    roomsEl.innerHTML = h.rooms.map((r) => {
      const items = h.items.filter((it) => it.room_id === r.id);
      const bound = items.filter((it) => it.device).length;
      const devs = (r.device_ids || []).map((id) => state.devices.find((d) => d.id === id)).filter(Boolean);
      return `<div class="room-row">
        <div class="room-ico">${/厨|kitchen/i.test(r.name) ? '🍳' : /卫|浴|bath/i.test(r.name) ? '🚿' : /卧|bed/i.test(r.name) ? '🛏️' : '🛋️'}</div>
        <div><div class="room-name">${esc(r.name)}</div><div class="room-meta">${r.area} m² · ${items.length} 件物品${bound ? ` · ${bound} 件已绑定` : ''}</div></div>
        <div class="room-tags">${devs.slice(0, 3).map((d) => `<span class="badge blue">${esc(d.name)}${d.state && d.state.on_off === false ? ' · 关' : ''}</span>`).join('')}${devs.length > 3 ? `<span class="badge">+${devs.length - 3}</span>` : ''}${!devs.length ? `<span class="badge">${items.slice(0, 2).map((i) => esc(i.label)).join('、')}${items.length > 2 ? '…' : ''}</span>` : ''}</div>
      </div>`;
    }).join('');
  }

  // 平台状态
  $('#dash-platforms').innerHTML = state.platforms.map((p) => {
    const cls = p.status === 'connected' ? 'ok' : p.status === 'error' ? 'danger' : p.status === 'connecting' ? 'warn' : '';
    return `<div class="prow">
      <div class="p-ico">${PLATFORM_ICON[p.id] || '🔌'}</div>
      <div><div class="p-name">${esc(p.meta.name)}</div><div class="p-sub">${p.enabled ? `${p.device_count} 台设备` : '未启用 · 点击接入中心可开启'}${p.enabled && p.last_success_at ? ' · 更新于 ' + fmtTime(p.last_success_at) : ''}</div>${p.enabled && p.last_error ? `<div class="p-err">${esc(p.last_error)}</div>` : ''}</div>
      <div class="p-right"><span class="badge ${cls}">${STATUS_LABEL[p.status] || p.status}</span></div>
    </div>`;
  }).join('');

  // 功耗
  const powerDevs = state.devices.filter((d) => d.online && d.capabilities.includes('power_w') && Number(d.state.power_w) > 0).sort((a, b) => Number(b.state.power_w) - Number(a.state.power_w));
  const maxP = Math.max(1, ...powerDevs.map((d) => Number(d.state.power_w)));
  $('#dash-power').innerHTML = `
    <div class="power-total"><b>${fmtNum(s.power_w_total)}</b><span>W · 合计自 ${s.power_sources} 个在线来源</span></div>
    ${powerDevs.length ? powerDevs.slice(0, 9).map((d) => `
      <div class="power-row clickable" data-locate-device="dev:${esc(d.id)}" title="点击在 3D 全屋中聚焦该设备（先房间，再点聚焦模型）"><span class="pw-name" title="${esc(d.name)}">${esc(d.name)}${d.platform === 'powerlens' ? ' · PL' : ''}</span>
      <div class="power-bar"><i style="width:${Math.max(4, Math.round(Number(d.state.power_w) / maxP * 100))}%"></i></div>
      <span class="pw-val">${fmtNum(d.state.power_w)} W</span></div>`).join('') : '<div class="hint">暂无功耗数据。打开仿真空调/插座等设备，或在接入中心启用 PowerLens 节点。</div>'}`;
  $('#dash-power-sub').textContent = state.devices.some((d) => d.platform === 'powerlens') ? '已合并 PowerLens 局域网节点功耗' : '来自各平台设备的 power_w 遥测 + PowerLens 节点';
  $('#dash-platforms').closest('.card').querySelector('.card-sub').textContent = `已启用 ${enabled.length} 个 · 已连接 ${connected.length} 个 · 可全部关闭`;
  refreshPcCard();
}

/* ============================================================ device controls */
function renderDeviceControls(dev) {
  const specs = state.capabilities || {};
  const caps = dev.capabilities || [];
  const controls = caps.filter((c) => specs[c] && specs[c].control);
  if (!controls.length) return `<div class="hint" style="margin-top:2px">该设备仅提供遥测数据，无控制能力。</div>`;
  return `<div class="controls" data-controls-device="${esc(dev.id)}">` + controls.map((cap) => controlRowHtml(dev, cap, specs[cap])).join('') + '</div>';
}

function controlRowHtml(dev, cap, spec) {
  const val = dev.state ? dev.state[cap] : undefined;
  const dis = dev.online ? '' : ' disabled';
  const attrs = `data-device-control data-device="${esc(dev.id)}" data-cap="${esc(cap)}"`;
  if (spec.kind === 'bool') {
    return `<div class="ctl"><span class="c-label">${esc(spec.label)}</span><div class="c-body">
      <label class="switch"><input type="checkbox" ${attrs} ${val ? 'checked' : ''}${dis}><span></span></label>
      <span class="c-val" data-bool-label>${val ? '开' : '关'}</span></div></div>`;
  }
  if (spec.kind === 'enum') {
    const opts = (spec.values || []).map((v) => `<option value="${esc(v)}" ${v === val ? 'selected' : ''}>${esc(enumLabel(cap, v))}</option>`).join('');
    return `<div class="ctl"><span class="c-label">${esc(spec.label)}</span><div class="c-body"><select class="input" ${attrs}${dis}>${opts}</select></div></div>`;
  }
  const step = spec.kind === 'float' ? 0.5 : 1;
  const unit = spec.unit || '';
  return `<div class="ctl"><span class="c-label">${esc(spec.label)}</span><div class="c-body">
    <input type="range" min="${spec.min}" max="${spec.max}" step="${step}" value="${Number(val ?? spec.min)}" ${attrs} data-unit="${esc(unit)}" data-kind="${spec.kind}"${dis}>
    <span class="c-val" data-ctl-val>${fmtNum(val)}${unit ? ' ' + esc(unit) : ''}</span></div></div>`;
}

function syncDeviceControls(root) {
  if (!root) return;
  $$('[data-device-control]', root).forEach((el) => {
    const dev = state.devices.find((d) => d.id === el.dataset.device);
    if (!dev) return;
    const cap = el.dataset.cap; const val = dev.state ? dev.state[cap] : undefined;
    if (document.activeElement === el) {
      if (el.type === 'range') { /* 拖动中不覆盖 */ } else return;
    }
    if (el.type === 'checkbox') {
      el.checked = !!val; el.disabled = !dev.online;
      const lbl = el.closest('.c-body') && el.closest('.c-body').querySelector('[data-bool-label]');
      if (lbl) lbl.textContent = val ? '开' : '关';
    } else if (el.tagName === 'SELECT') {
      if (val !== undefined) el.value = val; el.disabled = !dev.online;
    } else if (el.type === 'range') {
      if (val !== undefined) el.value = val; el.disabled = !dev.online;
      const out = el.closest('.c-body') && el.closest('.c-body').querySelector('[data-ctl-val]');
      if (out) out.textContent = fmtNum(val) + (el.dataset.unit ? ' ' + el.dataset.unit : '');
    }
  });
  $$('[data-tm-device]', root).forEach((el) => {
    const dev = state.devices.find((d) => d.id === el.dataset.tmDevice);
    if (!dev) return;
    const cap = el.dataset.tmCap; const spec = (state.capabilities || {})[cap] || {};
    el.innerHTML = `${esc(fmtNum(dev.state ? dev.state[cap] : null))}${spec.unit ? `<small>${esc(spec.unit)}</small>` : ''}`;
  });
  $$('[data-dev-status]', root).forEach((el) => {
    const dev = state.devices.find((d) => d.id === el.dataset.devStatus);
    if (!dev) return;
    el.textContent = dev.online ? '在线' : '离线';
    el.className = 'badge ' + (dev.online ? 'ok' : 'danger');
  });
}

async function sendControl(deviceId, capability, value) {
  const dev = state.devices.find((d) => d.id === deviceId);
  try {
    await api(`/api/devices/${encodeURIComponent(deviceId)}/control`, { method: 'POST', json: { capability, value } });
    const spec = (state.capabilities || {})[capability] || {};
    const pretty = spec.kind === 'bool' ? (value ? '开' : '关') : (spec.kind === 'enum' ? enumLabel(capability, value) : `${fmtNum(value)}${spec.unit ? ' ' + spec.unit : ''}`);
    toast(`已发送：${dev ? dev.name : deviceId} · ${spec.label || capability} → ${pretty}`, 'ok');
    await refreshDevices(true, 'control');
    await refreshHouse();
  } catch (e) {
    toast(e.message, 'err');
    await refreshDevices(true, 'revert');
    await refreshHouse();
  }
}

function parseControlValue(el) {
  if (el.type === 'checkbox') return el.checked;
  if (el.tagName === 'SELECT') return el.value;
  if (el.type === 'range') return Number(el.value);
  return el.value;
}

document.addEventListener('input', (e) => {
  const el = e.target.closest && e.target.closest('[data-device-control]');
  if (!el || el.type !== 'range') return;
  const out = el.closest('.c-body') && el.closest('.c-body').querySelector('[data-ctl-val]');
  if (out) out.textContent = fmtNum(el.value) + (el.dataset.unit ? ' ' + el.dataset.unit : '');
});
document.addEventListener('change', (e) => {
  const el = e.target.closest && e.target.closest('[data-device-control]');
  if (!el) return;
  if (el.type === 'checkbox') {
    const lbl = el.closest('.c-body') && el.closest('.c-body').querySelector('[data-bool-label]');
    if (lbl) lbl.textContent = el.checked ? '开' : '关';
  }
  sendControl(el.dataset.device, el.dataset.cap, parseControlValue(el));
});

/* ============================================================ devices page */
function filteredDevices() {
  const f = state.devFilters; const q = f.search.trim().toLowerCase();
  return state.devices.filter((d) => {
    if (f.platform !== 'all' && d.platform !== f.platform) return false;
    if (f.category !== 'all' && d.category !== f.category) return false;
    if (q && !(`${d.name} ${d.room || ''} ${d.manufacturer || ''} ${d.model || ''}`.toLowerCase().includes(q))) return false;
    return true;
  });
}

function boundItemFor(deviceId) {
  if (!state.house || !state.house.bindings) return null;
  const itemId = Object.keys(state.house.bindings).find((k) => state.house.bindings[k] === deviceId);
  return itemId ? state.house.items.find((it) => it.id === itemId) : null;
}

function devCardHtml(d) {
  const specs = state.capabilities || {};
  const caps = d.capabilities || [];
  const telemetry = caps.filter((c) => specs[c] && !specs[c].control);
  const controls = caps.filter((c) => specs[c] && specs[c].control);
  const dup = state.duplicates.some((g) => g.includes(d.id));
  const bound = boundItemFor(d.id);
  const cls = d.platform === 'demo' ? 'accent' : d.platform === 'powerlens' ? 'purple' : d.platform === 'haier' ? 'blue' : '';
  const platformName = (state.platforms.find((p) => p.id === d.platform) || { meta: { name: d.platform } }).meta.name;
  return `<article class="dev-card ${d.online ? '' : 'offline'}" data-device-card="${esc(d.id)}">
    <div class="dev-head">
      <div class="dev-ico">${CATEGORY_ICON[d.category] || '📦'}</div>
      <div style="min-width:0"><div class="dev-name">${esc(d.name)}</div><div class="dev-sub">${esc(CATEGORY_LABEL[d.category] || d.category)}${d.room ? ' · ' + esc(d.room) : ''}${d.model ? ' · ' + esc(d.model) : ''}</div></div>
      <div class="dev-badges">
        <span class="badge ${cls}">${esc(platformName)}</span>
        <span class="badge ${d.online ? 'ok' : 'danger'}" data-dev-status="${esc(d.id)}">${d.online ? '在线' : '离线'}</span>
      </div>
    </div>
    ${bound ? `<div><span class="badge accent">🔗 已绑定到 3D 物品：${esc(bound.label)}</span></div>` : ''}
    ${dup ? `<div class="dup-note">⚠ 可能与其他平台设备重复（同名同类），可停用其中一个平台或忽略</div>` : ''}
    ${telemetry.length ? `<div class="telemetry">${telemetry.map((cap) => {
      const sp = specs[cap];
      return `<div class="tm"><div class="t-label">${esc(sp.label)}</div><div class="t-val" data-tm-device="${esc(d.id)}" data-tm-cap="${esc(cap)}">${esc(fmtNum(d.state[cap]))}${sp.unit ? `<small>${esc(sp.unit)}</small>` : ''}</div></div>`;
    }).join('')}</div>` : ''}
    ${controls.length ? `<div class="dev-controls">${controls.map((cap) => controlRowHtml(d, cap, specs[cap])).join('')}</div>` : ''}
    <div class="dev-locate-row"><button class="btn ghost sm" data-locate-device="dev:${esc(d.id)}" title="在 3D 全屋中先聚焦所在房间，再次点击聚焦设备 3D 模型">📍 在 3D 中聚焦（房间 → 设备模型）</button></div>
  </article>`;
}

function renderDevices() {
  const grid = $('#devices-grid');
  // 筛选下拉
  const pf = $('#dev-platform-filter'); const cf = $('#dev-category-filter');
  const platformsWithDevices = Array.from(new Set(state.devices.map((d) => d.platform)));
  pf.innerHTML = `<option value="all">全部平台</option>` + platformsWithDevices.map((pid) => {
    const p = state.platforms.find((x) => x.id === pid);
    return `<option value="${esc(pid)}">${esc(p ? p.meta.name : pid)}</option>`;
  }).join('');
  pf.value = state.devFilters.platform;
  const cats = Array.from(new Set(state.devices.map((d) => d.category)));
  cf.innerHTML = `<option value="all">全部类别</option>` + cats.map((c) => `<option value="${esc(c)}">${esc(CATEGORY_LABEL[c] || c)}</option>`).join('');
  cf.value = state.devFilters.category;

  const list = filteredDevices();
  $('#dev-count-label').textContent = `显示 ${list.length} / 共 ${state.devices.length} 台设备`;
  if (!state.devices.length) {
    grid.innerHTML = `<div class="card" style="grid-column:1/-1"><div class="empty small-empty"><div class="empty-ico">🔌</div><h3>当前没有设备</h3><p>你正处于零平台接入模式。去「接入中心」启用内置仿真家居、Home Assistant 桥接、海尔智家或 PowerLens 节点。</p><button class="btn primary sm" data-goto="access">去接入中心</button></div></div>`;
    return;
  }
  grid.innerHTML = list.length ? list.map(devCardHtml).join('') : `<div class="card" style="grid-column:1/-1"><div class="empty small-empty"><div class="empty-ico">🔍</div><p>没有符合筛选条件的设备。</p></div></div>`;
}

function updateItemDetailLive() {
  const panel = $('#item-detail');
  if (!panel || !state.house) return;
  syncDeviceControls(panel);
}

/* ============================================================ access page */
function configFieldHtml(f, cfg, secretsSet) {
  const val = cfg[f.key] ?? '';
  const savedSecret = f.secret && secretsSet.includes(f.key);
  const ph = f.secret ? (savedSecret ? '已保存，留空保持不变' : (f.placeholder || '请输入')) : (f.placeholder || '');
  const attrs = `data-cfg-key="${esc(f.key)}" data-cfg-type="${esc(f.type || 'text')}"`;
  const req = f.required ? ' <span class="req">*</span>' : '';
  if (f.type === 'bool') {
    return `<div class="cfg-field"><label class="check" style="color:var(--text);justify-content:flex-start;margin-bottom:0"><input type="checkbox" ${attrs} ${val ? 'checked' : ''}><span>${esc(f.label)}</span></label>${f.help ? `<div class="f-help">${esc(f.help)}</div>` : ''}</div>`;
  }
  let input;
  if (f.type === 'textarea') input = `<textarea class="input" rows="2" ${attrs} placeholder="${esc(ph)}">${esc(val)}</textarea>`;
  else if (f.type === 'select') input = `<select class="input" ${attrs}>${(f.options || []).map((o) => `<option value="${esc(o.value)}" ${o.value === val ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select>`;
  else {
    const t = f.type === 'password' ? 'password' : f.type === 'number' ? 'number' : 'text';
    input = `<input class="input" type="${t}" ${attrs} value="${esc(val)}" placeholder="${esc(ph)}" autocomplete="off" spellcheck="false">`;
  }
  return `<div class="cfg-field"><label><span>${esc(f.label)}${req}</span>${savedSecret ? '<span class="secret-tag">已保存 · 留空保持不变</span>' : ''}</label>${input}${f.help ? `<div class="f-help">${esc(f.help)}</div>` : ''}</div>`;
}

function readConfigFields(card) {
  const out = {};
  $$('[data-cfg-key]', card).forEach((el) => {
    const key = el.dataset.cfgKey; const type = el.dataset.cfgType;
    out[key] = type === 'bool' ? el.checked : el.value;
  });
  return out;
}

function platformDetailText(p) {
  if (!p.enabled) return '';
  if (p.id === 'powerlens') {
    const d = p.detail || {};
    return `发现节点 ${(d.discovered || []).length} 个 · 轮询目标 ${d.targets || 0} 个`;
  }
  if (p.id === 'demo') return '仿真数据 · 12 台虚拟设备 · 可在上方开关随时关闭';
  if (p.last_success_at) return `最近成功轮询：${fmtTime(p.last_success_at)}`;
  return '';
}

function platformCardHtml(p) {
  const cls = p.status === 'connected' ? 'ok' : p.status === 'error' ? 'danger' : p.status === 'connecting' ? 'warn' : '';
  const fields = (p.meta.config_fields || []).map((f) => configFieldHtml(f, p.config || {}, p.secrets_set || [])).join('');
  return `<article class="pcard ${p.enabled ? 'enabled' : ''}" data-platform-card="${esc(p.id)}">
    <div class="pcard-head">
      <div class="p-ico">${PLATFORM_ICON[p.id] || '🔌'}</div>
      <div style="min-width:0"><h3>${esc(p.meta.name)} <span class="badge blue">${esc(p.meta.transport_label || p.meta.transport)}</span> <span class="badge ${cls}" data-platform-status>${STATUS_LABEL[p.status] || p.status}</span></h3><div class="vendor">${esc(p.meta.vendor)} · 适配器 <code>${esc(p.id)}</code></div></div>
      <div class="pcard-switch"><span>${p.enabled ? '已启用' : '未启用'}</span><label class="switch"><input type="checkbox" data-platform-toggle="${esc(p.id)}" ${p.enabled ? 'checked' : ''}><span></span></label></div>
    </div>
    <div class="pcard-desc">${esc(p.meta.description)}</div>
    ${p.meta.notes ? `<div class="pcard-notes">${esc(p.meta.notes)}</div>` : ''}
    ${p.enabled && p.last_error ? `<div class="test-result err">${esc(p.last_error)}</div>` : ''}
    ${fields ? `<div class="cfg-grid">${fields}</div>` : ''}
    <div class="pcard-actions">
      <button class="btn primary sm" data-platform-save="${esc(p.id)}">${p.enabled ? '保存配置' : '保存并启用'}</button>
      <button class="btn sm" data-platform-test="${esc(p.id)}">测试连接</button>
      ${p.meta.supports_oauth ? `<button class="btn warn sm" data-platform-oauth="${esc(p.id)}">去授权</button>` : ''}
      ${p.enabled ? `<button class="btn ghost sm" data-platform-disable="${esc(p.id)}">停用</button>` : ''}
      <span class="muted small" style="margin-left:auto">${p.enabled ? `${p.device_count} 台设备${p.last_success_at ? ' · ' + fmtTime(p.last_success_at) : ''}` : ''}</span>
    </div>
    <div class="detail-line">${esc(platformDetailText(p))}</div>
    <div data-test-slot></div>
  </article>`;
}

function providerCardHtml(p) {
  const fields = (p.fields || []).map((f) => configFieldHtml(f, p.config || {}, p.secrets_set || [])).join('');
  const statusCls = p.status === 'ready' ? 'ok' : p.status === 'unconfigured' ? 'warn' : '';
  return `<article class="pcard ${p.enabled ? 'enabled' : ''}" data-provider-card="${esc(p.id)}">
    <div class="pcard-head">
      <div class="p-ico">${PROVIDER_ICON[p.id] || '🧊'}</div>
      <div style="min-width:0"><h3>${esc(p.name)} <span class="badge ${p.kind === 'builtin' ? 'accent' : 'purple'}">${p.kind === 'builtin' ? '内置 · 离线' : 'MCP · Streamable HTTP'}</span> <span class="badge ${statusCls}">${esc(p.status_text)}</span></h3><div class="vendor">服务 ID <code>${esc(p.id)}</code>${p.endpoint ? ` · ${esc(p.endpoint)}` : ''}</div></div>
      <div class="pcard-switch"><span>${p.enabled ? '已启用' : '未启用'}</span><label class="switch"><input type="checkbox" data-provider-toggle="${esc(p.id)}" ${p.enabled ? 'checked' : ''}><span></span></label></div>
    </div>
    <div class="pcard-desc">${esc(p.description)}</div>
    ${p.error ? `<div class="test-result err">${esc(p.error)}</div>` : ''}
    ${fields ? `<div class="cfg-grid">${fields}</div>` : '<div class="detail-line">无需配置，开箱即用。</div>'}
    <div class="pcard-actions">
      ${p.kind === 'mcp' ? `<button class="btn primary sm" data-provider-save="${esc(p.id)}">${p.enabled ? '保存配置' : '保存并启用'}</button><button class="btn sm" data-provider-test="${esc(p.id)}">测试 MCP 连接</button>` : ''}
      ${p.enabled && p.kind !== 'builtin' ? `<button class="btn ghost sm" data-provider-disable="${esc(p.id)}">停用</button>` : ''}
    </div>
    <div data-test-slot></div>
  </article>`;
}

function renderAccess() {
  const enabled = state.platforms.filter((p) => p.enabled).length;
  $('#access-platform-count').textContent = `${enabled} / ${state.platforms.length} 已启用 · 可全部关闭进入零平台模式`;
  $('#access-platforms').innerHTML = state.platforms.map(platformCardHtml).join('');
  $('#access-providers').innerHTML = state.providers.map(providerCardHtml).join('');
}

function setTestResult(card, ok, message) {
  const slot = card.querySelector('[data-test-slot]');
  if (!slot) return;
  slot.innerHTML = `<div class="test-result ${ok ? 'ok' : 'err'}">${ok ? '✓ ' : '✕ '}${esc(message)}</div>`;
}

/* ============================================================ studio page */
function renderProviderSelect() {
  const sel = $('#studio-provider');
  if (!sel) return;
  const enabled = state.providers.filter((p) => p.enabled);
  sel.innerHTML = enabled.map((p) => `<option value="${esc(p.id)}" ${p.id === state.studio.provider ? 'selected' : ''}>${esc(p.name)}${p.kind === 'mcp' ? ' · MCP' : ' · 内置'}</option>`).join('') || '<option value="">（无可用服务，请先到接入中心启用）</option>';
  if (enabled.some((p) => p.id === state.studio.provider)) sel.value = state.studio.provider;
  else if (enabled.length) { state.studio.provider = enabled[0].id; sel.value = enabled[0].id; }
  else state.studio.provider = '';
}

function renderStudio() {
  renderProviderSelect();
  const kind = state.studio.kind;
  $$('#studio-kind button').forEach((b) => b.classList.toggle('active', b.dataset.kind === kind));
  const panel = $('#studio-source-panel');
  if (kind === 'demo') {
    panel.innerHTML = `<div class="dropzone"><div class="dz-title">🏠 示例三居室 · 5 个房间 · 23 件物品 · 63 m²</div>
      <div class="dz-sub">一键跑完整条管线：解析户型 → 调用所选 3D 服务逐件生成 GLB → 打包 house_v1.zip → 按规范校验。选内置生成器约 1 秒；选 Mock 3D MCP 会真实走 MCP JSON-RPC 调用。</div></div>`;
    $('#studio-hint').textContent = '无需准备素材，适合先验证 3D 生成与导入全链路';
  } else if (kind === 'scan') {
    panel.innerHTML = `<div class="dropzone"><div class="dz-title">📐 上传 3D 扫描 JSON（模拟 RoomPlan / ARCore 导出）</div>
      <div class="dz-sub">格式：<code>{"name","rooms":[{"id","name","polygon":[[x,z]...],"height"}],"walls":[...],"objects":[{"room_id","category","label","position":[x,y,z],"size":[w,h,d],"rotation_y","confidence"}]}</code>。没有 walls 时会按房间外接矩形自动生成外墙。</div>
      <div class="row gap wrap"><input type="file" id="studio-scan-file" accept=".json,application/json" class="input" style="max-width:250px"><button class="btn ghost sm" id="studio-scan-example">载入示例扫描 JSON</button></div>
      <div class="small ${state.studio.scanPayload ? 'badge ok' : 'muted'}">${state.studio.scanPayload ? `已载入：${esc(state.studio.scanName || 'scan.json')}（${(state.studio.scanPayload.rooms || []).length} 个房间 / ${(state.studio.scanPayload.objects || []).length} 件物品）` : '尚未载入扫描数据'}</div></div>`;
    $('#studio-hint').textContent = '房间与物品由扫描设备/视觉检测提供，3D AI 负责逐件生成物体模型';
  } else {
    panel.innerHTML = `<div class="dropzone"><div class="dz-title">🎥 上传走位视频录制（mp4 / mov / webm）</div>
      <div class="dz-sub">建议 4K、慢速平稳环拍，每个房间 30~60 秒、少遮挡。服务端用 ffmpeg 每 2 秒抽 1 帧（最多 8 帧）→ 调用所选服务的「视频理解工具」→ 生成户型与物品清单 → 3D 服务逐件生成模型。<br>⚠ 内置与 Mock 服务的视频理解目前是<b>演示识别器</b>（返回示例三居室布局，结果会明确标注）；接入真实 3D 重建 / 视频理解 MCP 后替换 vision_tool 即可。</div>
      <div class="row gap wrap"><input type="file" id="studio-video-file" accept="video/*,.mp4,.mov,.webm" class="input" style="max-width:280px"></div>
      <div class="small ${state.studio.videoFile ? 'badge ok' : 'muted'}">${state.studio.videoFile ? `已选择：${esc(state.studio.videoName)}（${fmtSize(state.studio.videoFile.size)}）` : '尚未选择视频'}</div></div>`;
    $('#studio-hint').textContent = '视频上传后抽帧并调用 MCP；处理需要数秒到数分钟';
  }
  const startBtn = $('#studio-start');
  startBtn.disabled = !!state.busy.studioStart;
  startBtn.textContent = state.busy.studioStart ? '上传 / 创建任务中…' : '开始生成';
  renderJobsList();
  renderJobPanel();
}

function renderJobsList() {
  const wrap = $('#studio-jobs-list');
  if (!wrap) return;
  if (!state.jobs.length) { wrap.innerHTML = `<div class="hint" style="margin-top:0">还没有生成任务。点击左侧「开始生成」创建第一个任务。</div>`; return; }
  const curId = state.studio.currentJob && state.studio.currentJob.id;
  wrap.innerHTML = state.jobs.map((j) => {
    const cls = j.status === 'done' ? 'ok' : j.status === 'failed' ? 'danger' : 'warn';
    const kindLabel = j.kind === 'demo' ? '示例户型' : j.kind === 'scan' ? '扫描 JSON' : '走位视频';
    return `<div class="job-row ${j.id === curId ? 'active' : ''}" data-job-id="${esc(j.id)}">
      <span class="j-kind">${kindLabel}</span>
      <span class="badge ${cls}">${STEP_LABEL[j.step] || j.status}</span>
      <span class="muted small">${esc(j.provider_name || j.provider)}</span>
      <span class="j-time">${fmtTime(j.created_at)}</span>
    </div>`;
  }).join('');
}

function renderJobPanel() {
  const panel = $('#job-panel'); const sub = $('#job-sub');
  if (!panel) return;
  const job = state.studio.currentJob;
  if (!job) { sub.textContent = '尚未创建任务'; panel.innerHTML = `<div class="empty small-empty"><div class="empty-ico">🧊</div><p>选择左侧来源与生成服务，点击「开始生成」。</p></div>`; return; }
  const kindLabel = job.kind === 'demo' ? '示例户型' : job.kind === 'scan' ? '扫描 JSON' : '走位视频';
  sub.textContent = `${job.id} · ${kindLabel} · ${job.provider_name || job.provider}`;
  const active = job.status === 'queued' || job.status === 'running';
  const statusCls = job.status === 'done' ? 'ok' : job.status === 'failed' ? 'danger' : 'warn';
  const statusText = { queued: '排队中', running: STEP_LABEL[job.step] || '进行中', done: '已完成', failed: '失败' }[job.status] || job.status;
  const logs = (job.logs || []).slice(-70).map((l) => `<div class="l-${esc(l.level || 'info')}"><span class="l-time">${fmtTime(l.ts)}</span>${esc(l.text)}</div>`).join('');
  let resultHtml = '';
  if (job.status === 'done' && job.result) {
    const r = job.result;
    const demoRec = r.recognition && r.recognition.mode === 'demo';
    resultHtml = `<div class="job-result">
      ${r.preview_url ? `<img src="${esc(r.preview_url)}?v=${encodeURIComponent(job.updated_at || '')}" alt="户型预览" loading="lazy">` : ''}
      <div class="res-stats">
        <span class="badge accent">${r.rooms} 个房间</span><span class="badge accent">${r.items} 件物品</span><span class="badge blue">${r.area_m2} m²</span><span class="badge">${Math.round(r.size_bytes / 1024)} KB</span>
        <span class="badge ${r.generator && r.generator.mode === 'mcp' ? 'purple' : ''}">${esc(r.generator && r.generator.mode === 'mcp' ? 'MCP 生成' : '内置生成')}</span>
        ${demoRec ? `<span class="badge warn">演示识别器 · 示例布局</span>` : ''}
      </div>
      ${r.video ? `<div class="small muted">视频 ${esc(r.video.width || '?')}×${esc(r.video.height || '?')} · ${esc(r.video.duration ?? '?')} 秒 · 抽取 ${r.video.frames} 帧</div>` : ''}
      ${demoRec ? `<div class="test-result err" style="color:#fcd34d;background:var(--warn-soft);border-color:rgba(251,191,36,.25)">识别结果来自演示识别器（${esc(r.recognition.note || '示例布局')}）。</div>` : ''}
      <div class="row gap wrap">
        <button class="btn primary" data-job-import="${esc(job.id)}">⬇ 导入到全屋 3D</button>
        <a class="btn ghost" href="${esc(r.package_url)}" download="house_v1.zip">下载 house_v1.zip</a>
      </div>
    </div>`;
  }
  panel.innerHTML = `<div class="job-panel">
    <div class="job-status-line"><span class="badge ${statusCls}">${esc(statusText)}</span><span class="muted small">${esc(job.message || '')}</span><span class="grow"></span><span class="muted small">${job.progress}%</span></div>
    <div class="progress ${job.status === 'failed' ? 'failed' : ''}"><i style="width:${Math.max(0, Math.min(100, job.progress || 0))}%"></i></div>
    ${job.error ? `<div class="job-msg err">${esc(job.error)}</div>` : ''}
    ${logs ? `<div class="console">${logs}</div>` : ''}
    ${active ? '<div class="small muted">任务运行中，进度通过 SSE + 轮询实时刷新…</div>' : ''}
    ${resultHtml}
  </div>`;
}

async function startStudioJob() {
  const kind = state.studio.kind; const provider = state.studio.provider;
  if (!provider) { toast('没有可用的 3D 生成服务，请先到接入中心启用', 'err'); return; }
  if (kind === 'scan' && !state.studio.scanPayload) { toast('请先选择扫描 JSON 文件，或点击「载入示例扫描 JSON」', 'err'); return; }
  if (kind === 'video' && !state.studio.videoFile) { toast('请先选择一段走位视频', 'err'); return; }
  state.busy.studioStart = true; renderStudio();
  try {
    let job;
    if (kind === 'demo') {
      job = (await api('/api/ai/jobs', { method: 'POST', json: { kind: 'demo', provider } })).job;
    } else if (kind === 'scan') {
      job = (await api('/api/ai/jobs', { method: 'POST', json: { kind: 'scan', provider, payload: state.studio.scanPayload } })).job;
    } else {
      const f = state.studio.videoFile;
      const q = new URLSearchParams({ kind: 'video', provider, filename: f.name || 'walkthrough.mp4', name: (f.name || '视频识别户型').replace(/\.[^.]+$/, '') });
      const res = await fetch('/api/ai/jobs/upload?' + q.toString(), { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: f });
      const text = await res.text(); let data = {}; try { data = JSON.parse(text); } catch (e) { data = { error: text }; }
      if (!res.ok) throw new Error(data.error || '上传失败');
      job = data.job;
    }
    state.studio.currentJob = job; state.studio.watchingJobId = job.id;
    toast(`已创建生成任务（${job.provider_name}）`, 'ok');
    renderStudio(); refreshJobs();
  } catch (e) { toast(e.message, 'err'); }
  finally { state.busy.studioStart = false; if (state.tab === 'studio') renderStudio(); }
}

async function importZipBytes(buffer) {
  let res;
  try { res = await fetch('/api/house/import', { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: buffer }); }
  catch (e) { throw new Error('无法连接 HomeLens 服务'); }
  const text = await res.text(); let data = {}; try { data = JSON.parse(text); } catch (e) { data = { error: text }; }
  if (!res.ok) {
    let msg = data.error || '导入失败';
    if (Array.isArray(data.details) && data.details.length) msg += '：' + data.details.slice(0, 3).join('；');
    throw new Error(msg);
  }
  return data;
}

function tickJobWatch() {
  const id = state.studio.watchingJobId;
  if (!id) return;
  api('/api/ai/jobs/' + encodeURIComponent(id)).then((job) => {
    if (state.studio.watchingJobId !== id) return;
    state.studio.currentJob = job;
    const finished = job.status === 'done' || job.status === 'failed';
    if (finished) {
      state.studio.watchingJobId = null;
      toast(job.status === 'done' ? '3D 户型包已生成，可导入全屋' : '生成失败：' + (job.error || ''), job.status === 'done' ? 'ok' : 'err');
      refreshJobs();
    }
    if (state.tab === 'studio') { renderJobPanel(); renderJobsList(); }
  }).catch(() => { /* 下一轮重试 */ });
}

/* ============================================================ 设备 → 3D 锚点 / 聚焦 / 详情 */
const DEVICE_COLOR = { light: '#fbbf24', climate: '#60a5fa', curtain: '#c084fc', switch: '#34d399', plug: '#34d399', sensor: '#f472b6', lock: '#f59e0b', purifier: '#67e8f9', appliance: '#60a5fa', media: '#a78bfa', vacuum: '#34d399', computer: '#2dd4bf', gateway: '#94a3b8', other: '#94a3b8' };

async function refreshPcCluster() {
  try { const c = await api('/api/powerlens/cluster'); state.pcCluster = c; }
  catch (e) { if (!state.pcCluster) state.pcCluster = { devices: [], summary: {}, enabled: false }; }
  if (state.tab === 'twin') {
    syncDeviceMarkers(); updateDeviceDetailLive(); updateTwinDeviceListLive();
  }
  return state.pcCluster;
}

function smartUiDevice(d) {
  const p = (state.platforms || []).find((x) => x.id === d.platform);
  return {
    key: 'dev:' + d.id, id: d.id, origin: 'platform', raw: d,
    name: d.name || d.id, category: d.category || 'other', roomHint: d.room || '',
    platform: d.platform, platformLabel: (p && p.meta && p.meta.name) || d.platform,
    online: !!d.online, capabilities: d.capabilities || [], state: d.state || {}, extras: d.vendor_extras || {},
  };
}

function pcUiDevices() {
  const c = state.pcCluster;
  const list = (c && Array.isArray(c.devices)) ? c.devices : [];
  return list.map((d) => {
    const id = d.is_self ? 'self' : String(d.key || d.node_id || `${d.ip}:${d.port}`);
    const isPhone = d.kind === 'phone' || ['android', 'harmonyos', 'ios'].includes(String(d.platform || '').toLowerCase());
    const nm = isPhone
      ? (d.is_self ? `本机手机${d.name ? ' · ' + d.name : ''}` : (d.name || '手机节点'))
      : (d.is_self ? `本机电脑${d.name ? ' · ' + d.name : ''}` : (d.name || '电脑节点'));
    return {
      key: 'pc:' + id, id: 'pc:' + id, origin: 'powerlens', raw: null,
      name: nm, category: isPhone ? 'phone' : 'computer', roomHint: isPhone ? '客厅' : '主卧', platform: 'powerlens',
      platformLabel: d.platform_label || d.platform || 'PowerLens',
      online: d.online !== false,
      capabilities: ['power_w', 'temperature'],
      state: { power_w: d.power_w, temperature: d.temp_c },
      extras: {
        cpu_percent: d.cpu_percent, mem_percent: d.mem_percent, mem_used_gb: d.mem_used_gb, mem_total_gb: d.mem_total_gb,
        temp_c: d.temp_c, today_wh: d.today_wh, power_mode: d.power_mode,
        net_down_mbps: d.net_down_mbps, net_up_mbps: d.net_up_mbps, ip: d.ip, port: d.port, is_self: !!d.is_self, error: d.error,
        kind: isPhone ? 'phone' : 'computer', battery_percent: d.battery_percent, battery_state: d.battery_state,
        battery_charging: d.battery_charging, battery_plugged: d.battery_plugged, battery_temp_c: d.battery_temp_c,
        screen_on: d.screen_on, demo: !!d.demo, platform: d.platform,
      },
    };
  });
}

function uiDeviceList() {
  const smart = (state.devices || []).filter((d) => d.platform !== 'powerlens').map(smartUiDevice);
  return smart.concat(pcUiDevices());
}
function uiDeviceByKey(key) { return uiDeviceList().find((u) => u.key === key) || null; }

function normRoomName(s) { return String(s || '').replace(/\s+/g, ''); }
function findRoomByHint(h, hint) {
  if (!h || !hint) return null;
  const q = normRoomName(hint);
  if (!q) return null;
  return h.rooms.find((r) => normRoomName(r.name) === q)
    || h.rooms.find((r) => normRoomName(r.name).includes(q) || q.includes(normRoomName(r.name)))
    || null;
}
function roomForPc(h) {
  if (!h) return null;
  return h.rooms.find((r) => r.name.includes('主卧'))
    || h.rooms.find((r) => h.items.some((it) => it.room_id === r.id && /laptop|monitor|desk|computer/i.test(it.category)))
    || h.rooms[0] || null;
}

function autoItemForDevice(u, h) {
  if (!h || !h.items) return null;
  if (u.origin === 'platform' && u.id) {
    const bounded = h.items.find((it) => it.device && it.device.id === u.id);
    if (bounded) return bounded;
  }
  if (u.category === 'phone' || (u.extras && u.extras.kind === 'phone')) return null;
  if (u.origin === 'powerlens' || u.category === 'computer' || /电脑|笔记本|主机/i.test(u.name || '')) {
    const laptop = h.items.find((it) => /laptop/i.test(it.category));
    if (laptop) return laptop;
    const mon = h.items.find((it) => /monitor/i.test(it.category));
    if (mon) return mon;
  }
  const room = u.origin === 'powerlens' ? roomForPc(h) : findRoomByHint(h, u.roomHint);
  const pool = room ? h.items.filter((it) => it.room_id === room.id) : h.items;
  const nm = `${u.name || ''} ${u.category || ''}`;
  const pick = (fn) => pool.find(fn) || null;
  if (u.category === 'media' || /电视/i.test(nm)) return pick((it) => /tv/i.test(it.category) || /电视/.test(it.label));
  if (u.category === 'climate' || /空调/i.test(nm)) return pick((it) => /^ac$/i.test(it.category) || /空调/.test(it.label));
  if (u.category === 'curtain' || /窗帘/i.test(nm)) return pick((it) => /curtain/i.test(it.category) || /窗帘/.test(it.label));
  if (u.category === 'vacuum' || /扫地/i.test(nm)) return pick((it) => /robot_vacuum|vacuum/i.test(it.category) || /扫地/.test(it.label));
  if (u.category === 'lock' || /门锁/i.test(nm)) return pick((it) => /entry_door|door|lock/i.test(it.category) || /门/.test(it.label)) || h.items.find((it) => /entry_door/i.test(it.category)) || null;
  if (u.category === 'light' || /灯/i.test(nm)) {
    const lamp = pick((it) => /lamp|light/i.test(it.category) || /灯/.test(it.label));
    if (lamp) return lamp;
    if (room && room.name.includes('主卧')) return pick((it) => /床头柜|斗柜/.test(it.label) || /nightstand/i.test(it.category));
    return null;
  }
  if (/冰箱/i.test(nm)) return pick((it) => /fridge/i.test(it.category) || /冰箱/.test(it.label));
  if (/净化|空气/i.test(nm)) return pick((it) => /purif/i.test(it.category) || /净化/.test(it.label));
  if (u.category === 'plug' || /插座/i.test(nm)) return pick((it) => /kitchen_stove|kitchen_base|socket/i.test(it.category));
  return null;
}

function resolveDeviceAnchor(u) {
  const h = state.house;
  if (!h) return { roomId: null, itemId: null, room: null, item: null, marker: true };
  const item = autoItemForDevice(u, h);
  let room = item ? h.rooms.find((r) => r.id === item.room_id) : null;
  if (!room) {
    if (u.origin === 'powerlens' && u.category === 'phone') room = h.rooms.find((r) => r.name.includes('客厅')) || roomForPc(h);
    else room = u.origin === 'powerlens' ? roomForPc(h) : findRoomByHint(h, u.roomHint);
  }
  if (!room && item) room = h.rooms.find((r) => r.id === item.room_id);
  if (!room) room = h.rooms.find((r) => r.name.includes('客厅')) || h.rooms[0] || null;
  return { roomId: room ? room.id : null, itemId: item ? item.id : null, room, item, marker: !item };
}

function pointInRoom(x, z, room) {
  const poly = room && room.polygon; if (!poly) return false;
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i][0], zi = poly[i][1], xj = poly[j][0], zj = poly[j][1];
    if (((zi > z) !== (zj > z)) && (x < (xj - xi) * (z - zi) / ((zj - zi) || 1e-9) + xi)) inside = !inside;
  }
  return inside;
}

function markerPositionForDevice(u, room, h) {
  let pos = null;
  const nm = `${u.name || ''} ${u.id || ''}`;
  if (u.origin === 'platform') {
    if (/客厅主灯|living_light/i.test(nm)) pos = [6.8, 2.34, 2.8];
    else if (/客厅空调|living_ac/i.test(nm)) pos = [6.8, 2.18, 0.42];
    else if (/客厅窗帘|living_curtain/i.test(nm)) pos = [7.55, 1.9, 5.35];
    else if (/温湿度|living_sensor/i.test(nm)) pos = [5.72, 1.55, 3.55];
    else if (/床头灯|bed_light/i.test(nm)) pos = [5.14, 1.12, 1.6];
    else if (/厨房.*插座|kitchen_plug/i.test(nm)) pos = [10.0, 1.05, 0.7];
    else if (/冰箱|fridge/i.test(nm)) pos = [10.6, 0.95, 2.35];
    else if (/净化器|purifier/i.test(nm)) pos = [2.0, 0.85, 4.75];
  }
  if (pos && pointInRoom(pos[0], pos[2], room)) return pos;
  const xs = room.polygon.map((p) => p[0]), zs = room.polygon.map((p) => p[1]);
  const minX = Math.min(...xs) + 0.42, maxX = Math.max(...xs) - 0.42;
  const minZ = Math.min(...zs) + 0.42, maxZ = Math.max(...zs) - 0.42;
  let hash = 0; for (const ch of String(u.key)) hash = ((hash * 31) + ch.charCodeAt(0)) >>> 0;
  const fx = (hash % 100) / 100, fz = ((hash >>> 7) % 100) / 100;
  return [minX + (maxX - minX) * fx, 1.65, minZ + (maxZ - minZ) * fz];
}

function readUiMetric(u, key) {
  if (u.origin === 'powerlens') {
    const x = u.extras || {};
    if (key === 'power_w') return u.state ? u.state.power_w : null;
    if (key === 'temperature') return x.temp_c;
    return x[key];
  }
  return u.raw && u.raw.state ? u.raw.state[key] : null;
}

function metricBox(label, value, unit, key, hero = false) {
  return `<div class="dm${hero ? ' hero' : ''}"><span>${esc(label)}</span><b><em data-dev-metric="${esc(key)}">${esc(value)}</em>${unit ? `<small>${esc(unit)}</small>` : ''}</b></div>`;
}

function deviceMetricsHtml(u) {
  if (u.origin === 'powerlens') {
    const x = u.extras || {};
    const mode = POWER_MODE_LABEL[x.power_mode] || x.power_mode || '';
    if (u.category === 'phone') {
      const pct = x.battery_percent == null ? null : Math.max(0, Math.min(100, Number(x.battery_percent)));
      const stateMap = { Charging: '充电中', Discharging: '放电中', Full: '已充满', 'Not charging': '未充电' };
      const charging = x.battery_charging || x.battery_state === 'Charging' || x.battery_state === 'Full';
      const subParts = [
        charging ? '⚡ ' + (stateMap[x.battery_state] || '充电中') : '🔋 ' + (stateMap[x.battery_state] || x.battery_state || '放电中'),
        x.screen_on === true ? '📱 亮屏（正在使用）' : (x.screen_on === false ? '🌙 熄屏' : ''),
        mode ? `功耗口径：${mode}` : '',
        x.demo ? '演示节点' : '',
      ].filter(Boolean);
      return `<div class="dd-metrics">
        ${metricBox('实时功耗', fmtNum(u.state ? u.state.power_w : null), 'W', 'power_w', true)}
        ${metricBox('今日总耗电', fmtNum(x.today_wh), 'Wh', 'today_wh')}
        ${metricBox('电池电量', pct == null ? '—' : fmtNum(pct), '%', 'battery_percent')}
        ${metricBox('电池温度', fmtNum(x.battery_temp_c), '°C', 'battery_temp_c')}
      </div>
      ${subParts.length ? `<div class="dd-subline">${esc(subParts.join(' · '))}</div>` : ''}
      <div class="dd-bars">
        <div class="dd-bar"><span>电量</span><i><em data-dev-bar="battery_percent" style="width:${pct == null ? 0 : pct}%"></em></i></div>
      </div>`;
    }
    const memText = (x.mem_used_gb != null || x.mem_total_gb != null) ? `内存 ${fmtNum(x.mem_used_gb)} / ${fmtNum(x.mem_total_gb)} GB` : '';
    const subParts = [mode ? `功耗口径：${mode}` : '', memText, x.ip ? `${x.ip}${x.port ? ':' + x.port : ''}` : ''].filter(Boolean);
    const cpu = x.cpu_percent == null ? '—' : fmtNum(x.cpu_percent);
    const mem = x.mem_percent == null ? '—' : fmtNum(x.mem_percent);
    return `<div class="dd-metrics">
      ${metricBox('实时功耗', fmtNum(u.state ? u.state.power_w : null), 'W', 'power_w', true)}
      ${metricBox('今日能耗', fmtNum(x.today_wh), 'Wh', 'today_wh')}
      ${metricBox('CPU 占用', cpu, '%', 'cpu_percent')}
      ${metricBox('内存占用', mem, '%', 'mem_percent')}
      ${metricBox('温度', fmtNum(x.temp_c), '°C', 'temp_c')}
      ${metricBox('网络下行', fmtNum(x.net_down_mbps), 'MB/s', 'net_down_mbps')}
      ${metricBox('网络上行', fmtNum(x.net_up_mbps), 'MB/s', 'net_up_mbps')}
    </div>
    ${subParts.length ? `<div class="dd-subline">${esc(subParts.join(' · '))}</div>` : ''}
    <div class="dd-bars">
      <div class="dd-bar"><span>CPU</span><i><em data-dev-bar="cpu_percent" style="width:${Math.max(0, Math.min(100, Number(x.cpu_percent) || 0))}%"></em></i></div>
      <div class="dd-bar"><span>内存</span><i><em data-dev-bar="mem_percent" style="width:${Math.max(0, Math.min(100, Number(x.mem_percent) || 0))}%"></em></i></div>
    </div>`;
  }
  const specs = state.capabilities || {};
  const caps = (u.capabilities || []).filter((c) => specs[c] && !specs[c].control);
  if (!caps.length) return '<div class="hint" style="margin:0">该设备未上报功耗 / 环境遥测。</div>';
  const order = ['power_w', 'energy_kwh', 'temperature', 'humidity', 'battery'];
  caps.sort((a, b) => ((order.indexOf(a) < 0 ? 99 : order.indexOf(a)) - (order.indexOf(b) < 0 ? 99 : order.indexOf(b))));
  const st = (u.raw && u.raw.state) || {};
  return `<div class="dd-metrics">${caps.map((c) => {
    const sp = specs[c] || {};
    return metricBox(sp.label || c, fmtNum(st[c]), sp.unit || '', c, c === 'power_w');
  }).join('')}</div>`;
}

function deviceDetailHtml(u) {
  const r = resolveDeviceAnchor(u);
  const roomLabel = r.room ? r.room.name : (u.roomHint || '未分配房间');
  const modelLabel = r.item ? r.item.label : '虚拟 3D 设备标记';
  const isPc = u.origin === 'powerlens';
  const active = state.focus && state.focus.type === 'device' && state.focus.key === u.key;
  const level = active ? state.focus.level : null;
  const isDeviceLevel = level === 'device';
  const specs = state.capabilities || {};
  const canControl = !isPc && u.raw && (u.capabilities || []).some((c) => specs[c] && specs[c].control);
  const metaModel = r.item
    ? `<span class="badge blue">3D 模型：${esc(modelLabel)}</span>`
    : `<span class="badge purple">3D 设备标记：${esc(modelLabel)}</span>`;
  const focusLabel = isDeviceLevel ? '✓ 已聚焦设备 3D 模型 · 点击重新聚焦' : '🎯 再次点击：聚焦设备 3D 模型';
  const statusAttr = isPc ? 'data-dd-status' : `data-dev-status="${esc(u.raw.id)}"`;
  return `<div class="device-detail" id="device-detail" data-device-detail="${esc(u.key)}">
    <div class="dd-head" data-focus-device="${esc(u.key)}" title="点击聚焦：先房间，再设备 3D 模型">
      <span class="dd-ico">${isPc ? (u.category === 'phone' ? '📱' : '💻') : (CATEGORY_ICON[u.category] || '🔌')}</span>
      <div><h4>${esc(u.name)}</h4><div class="d-sub">${esc(roomLabel)} · ${esc(u.platformLabel || u.platform || '')} · ${esc(CATEGORY_LABEL[u.category] || u.category)}</div></div>
      <span class="badge ${u.online ? 'ok' : 'danger'}" ${statusAttr}>${u.online ? '在线' : '离线'}</span>
    </div>
    <div class="focus-step-row" title="第一次点击聚焦房间，第二次点击聚焦设备模型">
      <span class="focus-step ${level === 'room' ? 'active' : ''}">① 聚焦房间${r.room ? ' · ' + esc(r.room.name) : ''}</span>
      <span class="focus-arrow">→</span>
      <span class="focus-step ${isDeviceLevel ? 'active' : ''}">② 聚焦设备 3D 模型</span>
    </div>
    <button class="btn ${isDeviceLevel ? 'ghost' : 'primary'} sm dd-focus-btn" data-focus-device="${esc(u.key)}">${focusLabel}</button>
    <div class="dd-meta">${metaModel}<span class="badge">${esc(CATEGORY_LABEL[u.category] || u.category)}</span>${u.online ? '' : '<span class="badge danger">离线</span>'}</div>
    ${canControl ? `<div class="dd-section"><div class="dd-section-title"><span>开关 / 控制</span><span>实时下发</span></div>${renderDeviceControls(u.raw)}</div>`
      : (!isPc ? '<div class="hint" style="margin:0">该设备仅提供遥测数据，无控制能力。</div>' : '')}
    <div class="dd-section">
      <div class="dd-section-title"><span>${isPc ? (u.category === 'phone' ? '手机耗电 · 电池 · 充电' : '耗电量 · 功耗 · 性能') : '耗电 / 环境遥测'}</span><span>${isPc ? 'PowerLens 实时' : '实时'}</span></div>
      ${deviceMetricsHtml(u)}
    </div>
    <div class="dd-actions">
      ${isPc ? '<button class="btn ghost sm" data-goto-tab="power">查看完整功耗 / 性能页</button>' : ''}
      <button class="btn ghost sm" data-device-back>← 返回设备列表</button>
    </div>
  </div>`;
}

function twinDeviceRowHtml(u) {
  const r = resolveDeviceAnchor(u);
  const roomName = r.room ? r.room.name : (u.roomHint || '未分配房间');
  const active = state.selectedDeviceKey === u.key;
  const isDeviceLevel = active && state.focus && state.focus.key === u.key && state.focus.level === 'device';
  const pw = readUiMetric(u, 'power_w');
  const hasPw = pw !== null && pw !== undefined;
  const icon = u.origin === 'powerlens' ? (u.category === 'phone' ? '📱' : '💻') : (CATEGORY_ICON[u.category] || '🔌');
  return `<div class="device-row ${active ? 'active' : ''}" data-focus-device="${esc(u.key)}" title="点击聚焦所在房间；再次点击聚焦设备 3D 模型">
    <span class="dr-ico">${icon}</span>
    <span class="dr-main"><span class="dr-name">${esc(u.name)}</span><span class="dr-sub">${esc(roomName)}${u.online ? '' : ' · 离线'} · ${r.item ? '模型：' + esc(r.item.label) : '3D 标记'}</span></span>
    <span class="dr-side">${hasPw ? `<span class="dr-w" data-dev-power="${esc(u.key)}">${fmtNum(pw)} W</span>` : ''}${active ? `<span class="badge ${isDeviceLevel ? 'accent' : 'blue'}">${isDeviceLevel ? '模型' : '房间'}</span>` : ''}</span>
  </div>`;
}

function twinDeviceListHtml(list) {
  if (!list.length) return '<div class="hint" style="margin:0">该房间当前没有可控设备或电脑节点。</div>';
  return list.map(twinDeviceRowHtml).join('');
}

function updateDeviceDetailLive() {
  const panel = $('#device-detail'); if (!panel) return;
  const u = uiDeviceByKey(panel.dataset.deviceDetail); if (!u) return;
  $$('[data-dev-metric]', panel).forEach((el) => {
    const v = readUiMetric(u, el.dataset.devMetric);
    el.textContent = fmtNum(v);
  });
  $$('[data-dev-bar]', panel).forEach((el) => {
    const v = Number(readUiMetric(u, el.dataset.devBar)) || 0;
    el.style.width = `${Math.max(0, Math.min(100, v))}%`;
  });
  const st = panel.querySelector('[data-dd-status]');
  if (st) { st.textContent = u.online ? '在线' : '离线'; st.className = 'badge ' + (u.online ? 'ok' : 'danger'); }
  if (u.origin === 'platform' && u.raw) syncDeviceControls(panel);
}

function updateTwinDeviceListLive() {
  $$('[data-dev-power]').forEach((el) => {
    const u = uiDeviceByKey(el.dataset.devPower); if (!u) return;
    const v = readUiMetric(u, 'power_w');
    el.textContent = (v === null || v === undefined) ? '' : `${fmtNum(v)} W`;
  });
}

function clearFocus() {
  state.focus = null; state.selectedDeviceKey = null;
  updateRoomHighlight(); updateSelectionBox();
}

function focusDeviceByKey(key, opts = {}) {
  const u = uiDeviceByKey(key);
  if (!u) { toast('该设备当前不可用，请稍后再试', 'err'); return; }
  if (!state.house) { toast('还没有 3D 户型，请先导入或生成户型', 'err'); switchTab('studio'); return; }
  const prev = state.focus;
  const same = !opts.reset && prev && prev.type === 'device' && prev.key === key;
  const level = same ? 'device' : 'room';
  const r = resolveDeviceAnchor(u);
  if (!r.roomId) { toast('该设备还没有匹配到房间', 'err'); return; }
  state.focus = { type: 'device', key, itemId: r.itemId, roomId: r.roomId, level };
  state.selectedDeviceKey = key;
  state.selectedItemId = r.itemId || null;
  state.roomFilter = 'all';
  if (opts.sideTab) state.twinSideTab = opts.sideTab;
  else if (state.tab !== 'twin') state.twinSideTab = 'devices';
  if (state.tab !== 'twin') {
    switchTab('twin');
    const sideEl = $('#twin-side'); if (sideEl) sideEl.scrollTop = 0;
    if (threeReady && state.house && sceneHouseId === state.house.id) {
      requestAnimationFrame(() => {
        renderTwinSide();
        const se = $('#twin-side'); if (se) se.scrollTop = 0;
        applyFocusVisuals(true);
      });
    }
  } else {
    renderTwinSide();
    const sideEl = $('#twin-side'); if (sideEl) sideEl.scrollTop = 0;
    applyFocusVisuals(true);
  }
}

function activateItem(itemId, opts = {}) {
  const h = state.house; if (!h) return;
  const item = h.items.find((it) => it.id === itemId); if (!item) return;
  if (item.device) {
    // 已绑定设备：走设备聚焦流程（房间 → 设备模型），并在物品页签保留物品详情
    if (opts.keepTab) state.twinSideTab = 'items';
    focusDeviceByKey('dev:' + item.device.id, opts.keepTab ? { sideTab: 'items' } : {});
    return;
  }
  const prev = state.focus;
  const same = prev && prev.type === 'item' && prev.key === itemId;
  const level = same ? 'device' : 'room';
  state.focus = { type: 'item', key: itemId, itemId, roomId: item.room_id, level };
  state.selectedItemId = itemId;
  state.selectedDeviceKey = null;
  state.roomFilter = 'all';
  if (!opts.keepTab) state.twinSideTab = 'items';
  renderTwinSide();
  applyFocusVisuals(true);
  if (opts.keepTab) {
    requestAnimationFrame(() => {
      const d = $('#item-detail');
      if (d && d.scrollIntoView) { try { d.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } catch (e) { /* ignore */ } }
    });
  }
}

function selectItem(itemId) { activateItem(itemId); }
function applyFocusVisuals(animate = true) {
  if (!three || !state.house) return;
  syncDeviceMarkers();
  updateRoomHighlight();
  updateSelectionBox();
  const f = state.focus;
  if (!f || !f.level) return;
  if (f.level === 'room') {
    const room = state.house.rooms.find((r) => r.id === f.roomId);
    if (room) focusRoomCamera(room, animate);
  } else {
    focusDeviceCamera(f, animate);
  }
}

/* ============================================================ twin side panel */
function renderTwinSide() {
  const side = $('#twin-side'); if (!side) return;
  const h = state.house;
  if (!h) {
    side.innerHTML = `<div class="empty small-empty"><div class="empty-ico">🏠</div><p>导入户型后，这里会列出房间与每间房的物品，并可把物品绑定到真实设备。</p></div>`;
    return;
  }
  const prevList = side.querySelector('.item-list'); const scrollTop = prevList ? prevList.scrollTop : 0;
  const prevDevList = side.querySelector('.device-mini-list'); const devScrollTop = prevDevList ? prevDevList.scrollTop : 0;
  const roomFilter = state.roomFilter;
  const items = h.items.filter((it) => roomFilter === 'all' || it.room_id === roomFilter);
  const roomName = (rid) => (h.rooms.find((r) => r.id === rid) || {}).name || rid;
  const roomOrder = new Map(h.rooms.map((r, i) => [r.id, i]));
  const sorted = items.slice().sort((a, b) => (roomOrder.get(a.room_id) - roomOrder.get(b.room_id)) || a.label.localeCompare(b.label, 'zh'));
  const genProvider = (h.manifest && h.manifest.generator && h.manifest.generator.provider) || '';
  const demoRec = h.manifest && h.manifest.recognition && h.manifest.recognition.mode === 'demo';
  const srcLabel = SOURCE_LABEL[h.source] || h.source;
  const sideTab = state.twinSideTab === 'devices' ? 'devices' : state.twinSideTab === 'fish' ? 'fish' : 'items';
  const allUiDevs = uiDeviceList();
  const uiDevs = roomFilter === 'all' ? allUiDevs : allUiDevs.filter((u) => resolveDeviceAnchor(u).roomId === roomFilter);
  const activeDevice = state.selectedDeviceKey ? uiDeviceByKey(state.selectedDeviceKey) : null;
  const focusedDevice = activeDevice && state.focus && state.focus.type === 'device' && state.focus.key === activeDevice.key ? activeDevice : null;
  const activeItem = state.selectedItemId ? h.items.find((it) => it.id === state.selectedItemId) : null;

  let sideBody = '';
  if (sideTab === 'devices') {
    if (focusedDevice) {
      sideBody = `${deviceDetailHtml(focusedDevice)}
        <details class="side-fold">
          <summary>切换其他设备（${uiDevs.length} 台）</summary>
          <div class="device-mini-list">${twinDeviceListHtml(uiDevs)}</div>
        </details>`;
    } else {
      sideBody = `<div class="side-block-title"><span>设备（点击聚焦房间，再点聚焦模型）</span><span>${uiDevs.length} 台</span></div>
        <div class="device-mini-list">${twinDeviceListHtml(uiDevs)}</div>
        <div class="hint" style="margin-top:0">点击任一智能家居或电脑节点：先聚焦所在房间；再次点击同一设备（或详情页里的聚焦按钮）会直接推进到该设备的 3D 模型，并在右侧显示开关控制、耗电量、功耗与性能。</div>`;
    }
  } else if (sideTab === 'fish') {
    sideBody = fishPanelHtml();
  } else {
    sideBody = `<div class="side-block-title"><span>物品清单（点击查看 / 绑定）</span><span>${sorted.length} 件</span></div>
      <div class="item-list">
        ${sorted.map((it) => { const bound = !!it.device; const active = it.id === state.selectedItemId; return `<div class="item-row ${active ? 'active' : ''}" data-item-select="${esc(it.id)}">
          <span class="i-emoji">${objIcon(it.category)}</span><span class="i-label">${esc(it.label)}</span>${bound ? '<span class="i-bound">●</span>' : ''}<span class="i-room">${esc(roomName(it.room_id))}</span></div>`; }).join('') || '<div class="hint" style="margin:0">该房间还没有物品。</div>'}
      </div>
      ${activeItem ? itemDetailHtml(h, activeItem) : '<div class="hint" style="margin:0">在 3D 场景或上方列表点击一件物品：第一次聚焦所在房间，再次点击聚焦物品 3D 模型；绑定设备后可在详情中控制和查看功耗。</div>'}`;
  }

  side.innerHTML = `
    <div class="house-title"><div><h3>${esc(h.name)}</h3><div class="sub">${esc(srcLabel)} · ${esc(genProvider || 'builtin')}${demoRec ? ' · 演示识别器' : ''}</div></div><span class="badge accent">${h.stats.area_m2} m²</span></div>
    <div class="stat-line"><span class="badge blue">${h.stats.rooms} 个房间</span><span class="badge blue">${h.stats.items} 件物品</span><span class="badge ok">${Object.keys(h.bindings || {}).length} 件已绑定</span></div>
    <div class="room-chips">
      <button class="chip-btn ${roomFilter === 'all' ? 'active' : ''}" data-twin-room="all">全部</button>
      ${h.rooms.map((r) => `<button class="chip-btn ${roomFilter === r.id ? 'active' : ''}" data-twin-room="${esc(r.id)}">${esc(r.name)}</button>`).join('')}
    </div>
    <div class="side-tabs side-tabs-3" role="tablist">
      <button class="side-tab ${sideTab === 'devices' ? 'active' : ''}" data-twin-side-tab="devices">🔌 设备 <small>${allUiDevs.length}</small></button>
      <button class="side-tab ${sideTab === 'fish' ? 'active' : ''}" data-twin-side-tab="fish" title="DeepSeek 大肥鱼 3D 状态">🐟 大肥鱼</button>
      <button class="side-tab ${sideTab === 'items' ? 'active' : ''}" data-twin-side-tab="items">📦 物品 <small>${sorted.length}</small></button>
    </div>
    ${sideBody}`;
  if (prevList) { const nl = side.querySelector('.item-list'); if (nl) nl.scrollTop = scrollTop; }
  if (prevDevList) { const nl = side.querySelector('.device-mini-list'); if (nl) nl.scrollTop = devScrollTop; }
  updateSelectionBox();
  applySceneFilter();
  updateDeviceMarkerVisibility();
}

/* ============================================================ DeepSeek 大肥鱼侧栏 */
function fishDetectChip(icon, label, active, detail) {
  return `<div class="fish-chip ${active ? 'on' : ''}"><span class="fc-ico">${icon}</span><span class="fc-text"><b>${esc(label)}</b><small>${esc(detail || '')}</small></span><i class="fc-dot"></i></div>`;
}

function fishPanelHtml() {
  const f = state.fish;
  if (!f) return `<div class="fish-panel"><div class="hint">正在读取 DeepSeek 大肥鱼状态…</div></div>`;
  const d = f.detected || {};
  const sweepOn = !!(d.sweeping && d.sweeping.active);
  const steamOn = !!(d.steam && d.steam.active);
  const phoneOn = !!(d.phone && d.phone.active);
  const watchOn = !!(d.watch_sleep && d.watch_sleep.active);
  const nightOn = !!(d.night && d.night.in_window);
  const steamProcs = (d.steam && d.steam.processes) || [];
  const phoneCount = d.phone ? Number(d.phone.count || 0) : 0;
  const phoneScreen = d.phone ? Number(d.phone.screen_on_count || 0) : 0;
  const bed = f.bedtime || {};
  const scenarios = f.scenarios || [];
  const promptText = f.mode === 'watch_sleep'
    ? '💤 大肥鱼已经换上睡衣、盖好被子睡着了，晚安～'
    : (f.mode === 'sleep_tip' ? '🌙 夜深人静，该睡觉了 — 放下手机，早点休息 💤' : '');
  const promptCard = f.prompt
    ? `<div class="fish-prompt">${esc(promptText)}</div>`
    : (f.night_note ? `<div class="fish-prompt soft">${esc(f.night_note)}</div>` : '');
  return `<div class="fish-panel mode-${esc(f.mode || 'idle')}">
    <div class="fish-status-card">
      <div class="fish-avatar">${esc(f.emoji || '🐟')}</div>
      <div class="fish-status-main">
        <div class="fish-name">DeepSeek 大肥鱼 <span class="badge ${f.scenario === 'auto' ? 'accent' : 'purple'}">${f.scenario === 'auto' ? '自动检测' : '手动场景'}</span></div>
        <h4>${esc(f.title || '')}</h4>
        <p>${esc(f.summary || '')}</p>
        <div class="fish-source">${esc(f.source || '')}</div>
      </div>
    </div>
    ${promptCard}
    <div class="side-block-title"><span>实时检测信号</span><span>自动判定</span></div>
    <div class="fish-detect-grid">
      ${fishDetectChip('🤖', '扫地机器人', sweepOn, sweepOn ? `${d.sweeping.device || '扫地机'} 正在清扫` : '未开启清扫')}
      ${fishDetectChip('📱', '手机使用', phoneOn, phoneCount ? `${phoneCount} 台手机 · ${phoneScreen} 台亮屏` : '暂无手机节点')}
      ${fishDetectChip('🎮', 'Steam 游戏', steamOn, steamOn ? (steamProcs.slice(0, 2).join('、') || '检测到游戏进程') : '未检测到游戏进程')}
      ${fishDetectChip('🌙', '夜深人静', nightOn, nightOn ? `${bed.local_time || ''} 处于 ${bed.start || '23:00'}–${bed.end || '06:00'}` : `${bed.start || '23:00'}–${bed.end || '06:00'} 触发提醒`)}
      ${fishDetectChip('⌚', '鸿蒙手表睡眠', watchOn, watchOn ? '已收到入睡信号' : '等待鸿蒙手表接入')}
    </div>
    <div class="side-block-title"><span>场景预览 / 手动切换</span><span>${scenarios.length} 个场景</span></div>
    <div class="fish-scenario-grid">
      ${scenarios.map((sc) => `<button class="fish-scen-btn ${f.scenario === sc.id ? 'active' : ''}" data-fish-scenario="${esc(sc.id)}" title="${esc(sc.hint || sc.label || '')}">
        <span class="fs-emoji">${esc(sc.emoji || '🐟')}</span><b>${esc(sc.label || sc.id)}</b></button>`).join('')}
    </div>
    <button class="btn primary sm fish-focus-btn" data-fish-focus>🐟 在 3D 中看大肥鱼</button>
    <div class="fish-watch-note">
      <b>⌚ 未来鸿蒙版接入点</b>
      <p>${esc((f.future && f.future.harmony_watch) || '当鸿蒙手表检测到入睡后，会通过 /api/fish/signal 上报睡眠信号，大肥鱼自动换上睡衣、躺在床上睡觉 💤。')}</p>
    </div>
  </div>`;
}

function itemDetailHtml(h, item) {
  if (!item) return '';
  const room = h.rooms.find((r) => r.id === item.room_id);
  const dev = item.device;
  const options = state.devices.map((d) => {
    return `<option value="${esc(d.id)}" ${dev && dev.id === d.id ? 'selected' : ''}>${esc(d.name)}${d.room ? ' · ' + esc(d.room) : ''}${d.online ? '' : '（离线）'}</option>`;
  }).join('');
  const specs = state.capabilities || {};
  const tm = dev ? (dev.capabilities || []).filter((c) => specs[c] && !specs[c].control) : [];
  const fullDev = dev ? state.devices.find((d) => d.id === dev.id) : null;
  return `<div class="item-detail" id="item-detail">
    <div class="detail-head"><span class="d-ico">${objIcon(item.category)}</span>
      <div><h4>${esc(item.label)}</h4><div class="d-sub">${esc(room ? room.name : item.room_id)} · ${esc(objLabel(item.category))}</div></div>
      <button class="btn ghost sm" style="margin-left:auto" data-item-close>关闭</button></div>
    <div class="detail-meta">
      <span class="badge ${item.source === 'generated' ? 'purple' : 'blue'}">${esc(SOURCE_LABEL[item.source] || item.source)}${item.confidence != null ? ' ' + Math.round(item.confidence * 100) + '%' : ''}</span>
      <span class="badge">${item.size.map((v) => Number(v).toFixed(2)).join(' × ')} m</span>
      ${item.mesh ? '<span class="badge">GLB</span>' : ''}
    </div>
    <div class="bind-row">
      <select class="input" id="bind-select" aria-label="选择绑定设备"><option value="">选择要绑定的设备…</option>${options}</select>
      <button class="btn primary sm" data-bind-btn="${esc(item.id)}">${dev ? '更换' : '绑定'}</button>
      ${dev ? `<button class="btn ghost sm" data-unbind-btn="${esc(item.id)}">解绑</button>` : ''}
    </div>
    ${dev ? `
      <div class="ctl" style="padding:0"><span class="c-label" style="flex-basis:auto">已绑定：${esc(dev.name)}</span><span class="badge ${dev.online ? 'ok' : 'danger'}" data-dev-status="${esc(dev.id)}">${dev.online ? '在线' : '离线'}</span></div>
      ${fullDev ? renderDeviceControls(fullDev) : ''}
      ${tm.length ? `<div class="telemetry">${tm.map((cap) => { const sp = specs[cap]; return `<div class="tm"><div class="t-label">${esc(sp.label)}</div><div class="t-val" data-tm-device="${esc(dev.id)}" data-tm-cap="${esc(cap)}">${esc(fmtNum(fullDev ? fullDev.state[cap] : null))}${sp.unit ? `<small>${esc(sp.unit)}</small>` : ''}</div></div>`; }).join('')}</div>` : ''}
      <button class="btn ghost sm item-focus-btn" data-focus-device="dev:${esc(dev.id)}" title="先聚焦房间，再次点击聚焦设备 3D 模型并显示设备详情">🎯 在 3D 中聚焦该设备（房间 → 模型）</button>
    ` : `<div class="hint" style="margin-top:0">还没有绑定设备。绑定后可直接在 3D 场景里控制这盏灯 / 空调 / 插座。</div>`}
  </div>`;
}

async function bindItemAction(itemId) {
  const sel = $('#bind-select');
  const deviceId = sel ? sel.value : '';
  if (!deviceId) { toast('请先在下拉框选择要绑定的设备', 'err'); return; }
  try {
    await api(`/api/house/items/${encodeURIComponent(itemId)}/bind`, { method: 'POST', json: { device_id: deviceId } });
    toast('绑定成功，可直接在 3D 场景中控制该设备', 'ok');
    await refreshDevices(true, 'control');
    await refreshHouse();
  } catch (e) { toast(e.message, 'err'); }
}

/* ============================================================ three.js scene */
let three = null;
let threeReady = false;
let sceneHouseId = null;
let selectionBox = null;
let labelEls = [];
let visiblePickMeshes = [];
let deviceGroup = null;
let deviceMarkerMap = new Map();
let devicePickMeshes = [];
let roomHighlight = null;
let cameraAnim = null;
const gltfCache = new Map();
// DeepSeek 大肥鱼 3D 角色
let fishRig = null;
let fishGroup = null;
let fishPickMeshes = [];
let fishMode = null;
let fishAnchorInfo = null;
let fishGoal = null;
let fishUiKey = '';

function ensureThree() {
  if (threeReady) return true;
  const canvas = $('#twin-canvas'); const wrap = $('#twin-canvas-wrap');
  if (!canvas || !wrap) return false;
  try {
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.06;
    const scene = new THREE.Scene(); scene.background = new THREE.Color('#091424'); scene.fog = new THREE.Fog('#091424', 28, 60);
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 300); camera.position.set(12.2, 16.8, 13.6);
    const controls = new OrbitControls(camera, canvas);
    controls.target.set(4.5, 0.3, 3.5); controls.enableDamping = true; controls.dampingFactor = 0.08;
    // 360° 自由环绕：不限制水平方位角；极角只做防穿地限制（几乎可贴地/俯视）
    controls.minPolarAngle = 0.03; controls.maxPolarAngle = Math.PI * 0.52; controls.minDistance = 1.6; controls.maxDistance = 48;
    controls.rotateSpeed = 0.85; controls.zoomSpeed = 0.9; controls.panSpeed = 0.85;
    controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
    if (THREE.TOUCH) controls.touches = { ONE: THREE.TOUCH.ROTATE, TWO: THREE.TOUCH.DOLLY_PAN };
    controls.addEventListener('start', cancelCameraAnim);
    controls.update();
    scene.add(new THREE.HemisphereLight(0xd6e9ff, 0x16243a, 1.2));
    const sun = new THREE.DirectionalLight(0xfff1dc, 2.3); sun.position.set(10, 17, 8); sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048); sun.shadow.camera.left = -12; sun.shadow.camera.right = 12; sun.shadow.camera.top = 12; sun.shadow.camera.bottom = -12;
    sun.shadow.camera.near = 0.5; sun.shadow.camera.far = 48; sun.shadow.bias = -0.0004; sun.shadow.radius = 2.5; scene.add(sun);
    const fill = new THREE.DirectionalLight(0x8fc4ff, 0.8); fill.position.set(-9, 9, -8); scene.add(fill);
    const ground = new THREE.Mesh(new THREE.PlaneGeometry(80, 80), new THREE.MeshStandardMaterial({ color: '#0b1729', roughness: 1, metalness: 0 }));
    ground.rotation.x = -Math.PI / 2; ground.position.y = -0.14; ground.receiveShadow = true; scene.add(ground);
    const grid = new THREE.GridHelper(80, 80, 0x284766, 0x14263d); grid.position.y = -0.135; grid.material.transparent = true; grid.material.opacity = 0.5; scene.add(grid);
    const houseGroup = new THREE.Group(); houseGroup.name = 'house'; scene.add(houseGroup);
    const loader = new GLTFLoader();
    const raycaster = new THREE.Raycaster(); const pointer = new THREE.Vector2();
    const state3 = { renderer, scene, camera, controls, houseGroup, loader, raycaster, pointer };
    let downPos = null;
    canvas.addEventListener('pointerdown', (e) => { cancelCameraAnim(); downPos = { x: e.clientX, y: e.clientY }; });
    canvas.addEventListener('pointerup', (e) => {
      if (!downPos) return; const moved = Math.hypot(e.clientX - downPos.x, e.clientY - downPos.y); downPos = null;
      if (moved < 6) pickAt(e);
    });
    canvas.addEventListener('pointermove', (e) => {
      if (!visiblePickMeshes.length && !devicePickMeshes.length && !fishPickMeshes.length) { canvas.style.cursor = 'grab'; return; }
      const hit = raycastAt(e);
      canvas.style.cursor = hit ? 'pointer' : 'grab';
    });
    const ro = new ResizeObserver(() => resizeThree()); ro.observe(wrap);
    three = state3; threeReady = true;
    ensureFish();
    resizeThree();
    (function animate(now) {
      requestAnimationFrame(animate);
      controls.update();
      updateDeviceMarkers(now || 0);
      updateFish(now || 0);
      renderer.render(scene, camera);
      updateLabels();
    })(performance.now());
    return true;
  } catch (e) {
    console.warn('WebGL 初始化失败', e);
    showTwinLoadError('WebGL 初始化失败：' + (e && e.message ? e.message : e));
    return false;
  }
}

function resizeThree() {
  if (!three) return;
  const wrap = $('#twin-canvas-wrap'); if (!wrap) return;
  const w = wrap.clientWidth, h = wrap.clientHeight;
  if (w < 10 || h < 10) return;
  three.renderer.setSize(w, h, false);
  three.camera.aspect = w / h; three.camera.updateProjectionMatrix();
}

function scheduleResize() {
  requestAnimationFrame(() => { resizeThree(); setTimeout(resizeThree, 60); setTimeout(resizeThree, 220); });
}

function loadGltf(url) {
  if (!gltfCache.has(url)) {
    const p = three.loader.loadAsync(url).catch((e) => { gltfCache.delete(url); throw e; });
    gltfCache.set(url, p);
  }
  return gltfCache.get(url);
}

function disposeGroup(group) {
  group.traverse((o) => {
    if (o.isMesh) {
      if (o.geometry) o.geometry.dispose();
      const mats = Array.isArray(o.material) ? o.material : [o.material];
      mats.forEach((m) => { if (m && m.dispose) m.dispose(); });
    }
  });
}

function cancelCameraAnim() {
  if (cameraAnim) { cancelAnimationFrame(cameraAnim.id); cameraAnim = null; }
}

function flyCamera(target, pos, duration = 700) {
  cancelCameraAnim();
  if (!three) return;
  if (!duration) {
    three.controls.target.copy(target); three.camera.position.copy(pos); three.controls.update(); updateLabels();
    return;
  }
  const startPos = three.camera.position.clone(); const startTarget = three.controls.target.clone();
  const anim = { id: 0 }; const t0 = performance.now();
  const step = (now) => {
    const k = Math.min(1, Math.max(0, (now - t0) / duration));
    const e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
    three.camera.position.lerpVectors(startPos, pos, e);
    three.controls.target.lerpVectors(startTarget, target, e);
    three.controls.update();
    if (k < 1) { anim.id = requestAnimationFrame(step); }
    else if (cameraAnim === anim) cameraAnim = null;
  };
  anim.id = requestAnimationFrame(step);
  cameraAnim = anim;
}

function focusRoomCamera(room, animate) {
  if (!three || !room) return;
  const xs = room.polygon.map((p) => p[0]), zs = room.polygon.map((p) => p[1]);
  const cx = (Math.min(...xs) + Math.max(...xs)) / 2;
  const cz = (Math.min(...zs) + Math.max(...zs)) / 2;
  const span = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...zs) - Math.min(...zs), 2.0);
  const target = new THREE.Vector3(cx, 0.75, cz);
  const dist = span * 1.05 + 1.6;
  const pos = new THREE.Vector3(cx + dist * 0.5, 0.75 + dist * 0.85, cz + dist * 0.9);
  flyCamera(target, pos, animate ? 700 : 0);
}

function focusDeviceCamera(f, animate) {
  if (!three) return;
  let center = null; let maxDim = 0.5;
  const item = f.itemId && state.house ? state.house.items.find((it) => it.id === f.itemId) : null;
  if (item) {
    center = new THREE.Vector3(
      Number(item.position[0]) || 0,
      (Number(item.position[1]) || 0) + Math.max(0.12, (Number(item.size[1]) || 0.3) * 0.5),
      Number(item.position[2]) || 0,
    );
    maxDim = Math.max(Number(item.size[0]) || 0.3, Number(item.size[1]) || 0.3, Number(item.size[2]) || 0.3, 0.35);
  } else {
    const marker = deviceMarkerMap.get(f.key);
    if (!marker) return;
    center = marker.position.clone(); center.y += 0.07; maxDim = 0.55;
  }
  // 相机落在房间内侧：从物品朝房间中心方向后退，并按房间边界收缩距离，避免被墙体遮挡
  const roomId = item ? item.room_id : f.roomId;
  const room = state.house ? state.house.rooms.find((r) => r.id === roomId) : null;
  let dx = 0.65, dz = 0.76;
  if (room && room.center) {
    const vx = Number(room.center[0]) - center.x;
    const vz = Number(room.center[1]) - center.z;
    const len = Math.hypot(vx, vz);
    if (len > 0.25) { dx = vx / len; dz = vz / len; }
  }
  const dist = THREE.MathUtils.clamp(maxDim * 2.1 + 1.25, 1.65, 4.6);
  let horiz = dist * 0.82;
  const margin = 0.36;
  const fits = (h) => {
    if (!room) return true;
    const px = center.x + dx * h, pz = center.z + dz * h;
    if (!pointInRoom(px, pz, room)) return false;
    return pointInRoom(px + margin, pz, room) && pointInRoom(px - margin, pz, room)
      && pointInRoom(px, pz + margin, room) && pointInRoom(px, pz - margin, room);
  };
  if (room) { while (horiz > 0.45 && !fits(horiz)) horiz -= 0.1; }
  const vertical = Math.max(0.55, horiz * 0.6);
  const pos = new THREE.Vector3(center.x + dx * horiz, center.y + vertical, center.z + dz * horiz);
  flyCamera(center, pos, animate ? 700 : 0);
}

/* ============================================================ DeepSeek 大肥鱼 · 3D 状态与定位 */
function houseRoomCenter(room) {
  if (room && Array.isArray(room.center) && room.center.length >= 2) return [Number(room.center[0]) || 0, Number(room.center[1]) || 0];
  if (!room || !room.polygon || !room.polygon.length) return [0, 0];
  const xs = room.polygon.map((p) => p[0]), zs = room.polygon.map((p) => p[1]);
  return [(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...zs) + Math.max(...zs)) / 2];
}

function findFishItem(h, ids, rx) {
  if (!h || !h.items) return null;
  for (const id of ids || []) { const it = h.items.find((x) => x.id === id); if (it) return it; }
  if (rx) return h.items.find((x) => rx.test(`${x.id || ''} ${x.category || ''} ${x.label || ''}`)) || null;
  return null;
}

function fishAnchor(mode) {
  const h = state.house;
  if (!h) return null;
  const living = h.rooms.find((r) => r.name.includes('客厅')) || h.rooms[0];
  const bedroom = h.rooms.find((r) => r.name.includes('主卧'))
    || h.rooms.find((r) => h.items.some((it) => it.room_id === r.id && /bed|床/i.test(`${it.category} ${it.label}`)))
    || living;
  const lc = houseRoomCenter(living);
  const roomOf = (it, fallback) => (it && h.rooms.find((r) => r.id === it.room_id)) || fallback;
  const robot = findFishItem(h, ['robot_vacuum'], /robot_vacuum|扫地/i);
  const sofa = findFishItem(h, ['sofa'], /sofa|沙发/i);
  const laptop = findFishItem(h, ['laptop'], /laptop|笔记本/i);
  const desk = findFishItem(h, ['desk'], /white_desk|电脑桌|书桌/i);
  let bed = findFishItem(h, ['bed_plaid'], /bed_plaid|双人床/i);
  if (!bed) bed = h.items.find((it) => it.room_id === bedroom.id && /bed|床/i.test(`${it.category} ${it.label}`) && !/次卧|bed2/i.test(`${it.id} ${it.label}`)) || null;

  if (mode === 'sweeping') {
    const room = roomOf(robot, living);
    if (robot) return { pos: [Number(robot.position[0]) - 0.55, 0.02, Number(robot.position[2]) + 0.05], rotY: -0.45, roomId: room.id, scale: 0.92 };
    const c = houseRoomCenter(room);
    return { pos: [c[0], 0.02, c[1] + 0.8], rotY: 0, roomId: room.id, scale: 0.92 };
  }
  if (mode === 'phone') {
    const room = roomOf(sofa, living);
    if (sofa) return { pos: [Number(sofa.position[0]) + 0.14, 0.43, Number(sofa.position[2]) + 0.38], rotY: Math.PI / 2, roomId: room.id, scale: 0.86 };
    const c = houseRoomCenter(room);
    return { pos: [c[0], 0.02, c[1] + 0.8], rotY: 0, roomId: room.id, scale: 0.86 };
  }
  if (mode === 'steam') {
    const room = roomOf(desk, bedroom);
    if (desk || laptop) {
      const lx = laptop ? Number(laptop.position[0]) : Number(desk.position[0]) + 0.55;
      const lz = laptop ? Number(laptop.position[2]) : Number(desk.position[2]);
      const topY = laptop ? Math.max(0.62, Number(laptop.position[1]) || 0) : (Number(desk.position[1]) || 0) + 0.76;
      return { pos: [lx - 0.18, topY + 0.01, lz - 0.26], rotY: Math.PI, roomId: room.id, scale: 0.86 };
    }
    const c = houseRoomCenter(room);
    return { pos: [c[0], 0.02, c[1]], rotY: Math.PI, roomId: room.id, scale: 0.86 };
  }
  if (mode === 'watch_sleep') {
    const room = roomOf(bed, bedroom);
    if (bed) return { pos: [Number(bed.position[0]), 0.59, Number(bed.position[2]) - 0.32], rotY: 0.06, roomId: room.id, scale: 0.86, lying: true };
    const c = houseRoomCenter(room);
    return { pos: [c[0], 0.02, c[1]], rotY: 0, roomId: room.id, scale: 0.86 };
  }
  if (mode === 'sleep_tip') {
    const room = roomOf(bed, bedroom);
    if (bed) return { pos: [Number(bed.position[0]) + 0.30, 0.59, Number(bed.position[2]) + 0.55], rotY: 0.35, roomId: room.id, scale: 0.9 };
    const c = houseRoomCenter(room);
    return { pos: [c[0], 0.02, c[1] + 0.4], rotY: 0.2, roomId: room.id, scale: 0.9 };
  }
  // idle：客厅空地
  return { pos: [lc[0] + 0.35, 0.02, lc[1] + 0.75], rotY: 0.2, roomId: living.id, scale: 0.94 };
}

function ensureFish() {
  if (!three || fishRig) return;
  fishRig = createFishMascot();
  fishGroup = fishRig.root;
  fishGroup.visible = false;
  fishGroup.traverse((o) => {
    o.userData.isFish = true;
    if (o.isMesh) fishPickMeshes.push(o);
  });
  three.scene.add(fishGroup);
}

function updateFishVisibility() {
  if (!fishGroup) return;
  let vis = !!(state.house && sceneHouseId === state.house.id && state.fish);
  if (vis && state.roomFilter !== 'all' && fishAnchorInfo && fishAnchorInfo.roomId && state.roomFilter !== fishAnchorInfo.roomId) vis = false;
  if (vis && state.onlyBound) vis = false;
  fishGroup.visible = vis;
}

function syncFish(animate = true) {
  if (!three || !fishRig || !state.house || sceneHouseId !== state.house.id) {
    if (fishGroup) fishGroup.visible = false;
    return;
  }
  const mode = (state.fish && state.fish.mode) || 'idle';
  const anchor = fishAnchor(mode);
  if (!anchor) { fishGroup.visible = false; return; }
  fishAnchorInfo = anchor;
  fishRig.setMode(mode);
  const target = new THREE.Vector3(anchor.pos[0], anchor.pos[1], anchor.pos[2]);
  const scale = anchor.scale || 0.92;
  fishGroup.scale.setScalar(scale);
  if (!animate || fishMode === null || fishMode === mode) {
    fishGroup.position.copy(target);
    fishGroup.rotation.y = anchor.rotY;
    fishGoal = null;
  } else {
    fishGoal = {
      from: fishGroup.position.clone(), to: target,
      rotFrom: fishGroup.rotation.y, rotTo: anchor.rotY,
      t0: performance.now(), dur: 860,
    };
  }
  fishMode = mode;
  updateFishVisibility();
}

function updateFish(now) {
  if (!fishRig) return;
  if (fishGroup && fishGroup.visible) fishRig.update(now);
  if (!fishGroup || !fishGoal) return;
  const k = Math.min(1, Math.max(0, (now - fishGoal.t0) / fishGoal.dur));
  const e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
  fishGroup.position.lerpVectors(fishGoal.from, fishGoal.to, e);
  fishGroup.position.y += Math.sin(Math.PI * k) * 0.14;
  let delta = fishGoal.rotTo - fishGoal.rotFrom;
  while (delta > Math.PI) delta -= Math.PI * 2;
  while (delta < -Math.PI) delta += Math.PI * 2;
  fishGroup.rotation.y = fishGoal.rotFrom + delta * e;
  if (k >= 1) { fishGroup.position.copy(fishGoal.to); fishGroup.rotation.y = fishGoal.rotTo; fishGoal = null; }
}

function focusFishCamera(animate = true) {
  if (!three || !state.house) return;
  const anchor = (fishGoal && fishAnchorInfo)
    ? { ...fishAnchorInfo, pos: fishGoal.to.toArray(), rotY: fishGoal.rotTo }
    : fishAnchorInfo;
  if (!anchor) return;
  const room = state.house.rooms.find((r) => r.id === anchor.roomId);
  const fwdX = Math.sin(anchor.rotY || 0), fwdZ = Math.cos(anchor.rotY || 0);
  const bx = anchor.pos[0], by = anchor.pos[1], bz = anchor.pos[2];
  const scale = anchor.scale || 0.9;
  // 取景中心放在大肥鱼身体 + 名牌 + 气泡的整体中部，保证状态气泡/名称牌都在画面里
  const cy = by + 0.73 * scale;
  const fits = (dist) => {
    if (!room) return true;
    const px = bx + fwdX * dist, pz = bz + fwdZ * dist;
    const m = 0.2;
    return pointInRoom(px, pz, room) && pointInRoom(px + m, pz, room) && pointInRoom(px - m, pz, room)
      && pointInRoom(px, pz + m, room) && pointInRoom(px, pz - m, room);
  };
  let dist = 2.25;
  while (dist > 0.86 && !fits(dist)) dist -= 0.08;
  const up = Math.min(1.0, Math.max(0.36, dist * 0.40 + 0.16));
  const look = new THREE.Vector3(bx, cy, bz);
  const pos = new THREE.Vector3(bx + fwdX * dist, cy + up, bz + fwdZ * dist);
  flyCamera(look, pos, animate ? 620 : 0);
}

function focusFish() {
  if (!state.house) { toast('还没有 3D 户型，请先导入或生成户型', 'err'); switchTab('studio'); return; }
  if (state.tab !== 'twin') switchTab('twin');
  state.twinSideTab = 'fish';
  state.focus = null; state.selectedDeviceKey = null; state.selectedItemId = null;
  renderTwinSide();
  updateRoomHighlight(); updateSelectionBox(); updateDeviceMarkerVisibility();
  const tryFocus = (attempt = 0) => {
    if (threeReady && state.house && sceneHouseId === state.house.id && fishGroup) {
      syncFish(true);
      updateFishVisibility();
      if (fishGroup.visible) focusFishCamera(true);
      else toast('大肥鱼当前被房间筛选隐藏了，切换到「全部」即可看到', 'err');
      return;
    }
    if (attempt < 30) setTimeout(() => tryFocus(attempt + 1), 100);
  };
  requestAnimationFrame(() => tryFocus(0));
}

function fishKey(f) {
  if (!f) return '';
  const d = f.detected || {};
  return [f.mode, f.scenario, f.title, f.summary, f.source, f.night_note || '',
    d.sweeping && d.sweeping.active, d.sweeping && d.sweeping.device,
    d.phone && d.phone.active, d.phone && d.phone.count, d.phone && d.phone.screen_on_count,
    d.steam && d.steam.active, (d.steam && d.steam.processes || []).join(','),
    d.watch_sleep && d.watch_sleep.active, d.night && d.night.in_window,
    f.bedtime && f.bedtime.local_time].join('|');
}

function updateFishHud() {
  const el = document.querySelector('#fish-hud'); if (!el) return;
  const f = state.fish;
  if (!f || !state.house) { el.hidden = true; el.innerHTML = ''; return; }
  el.hidden = false;
  el.className = 'fish-hud mode-' + (f.mode || 'idle') + (f.prompt ? ' prompt' : '');
  const sub = f.night_note || f.source || '';
  el.innerHTML = `<div class="fish-hud-emoji">${esc(f.emoji || '🐟')}</div>
    <div class="fish-hud-text"><b>${esc(f.title || 'DeepSeek 大肥鱼')}</b><span>${esc(f.summary || '')}</span><small>${esc(sub)}</small></div>
    <div class="fish-hud-actions"><button class="btn primary sm" data-fish-focus>看大肥鱼</button><button class="btn ghost sm" data-fish-side>换场景</button></div>`;
}

async function refreshFishState() {
  try {
    const f = await api('/api/fish/state');
    const prev = state.fish;
    const prevKey = fishKey(prev);
    const key = fishKey(f);
    state.fish = f;
    if (key !== prevKey) {
      fishUiKey = key;
      updateFishHud();
      if (state.tab === 'twin' && state.twinSideTab === 'fish') renderTwinSide();
      if (threeReady && state.house && sceneHouseId === state.house.id) syncFish(true);
      else if (state.tab === 'twin') scheduleResize();
    }
    return f;
  } catch (e) { return state.fish; }
}

async function setFishScenario(scenario) {
  try {
    const r = await api('/api/fish/scenario', { method: 'POST', json: { scenario } });
    state.fish = r;
    fishUiKey = fishKey(r);
    updateFishHud();
    if (state.tab === 'twin' && state.twinSideTab === 'fish') renderTwinSide();
    if (threeReady && state.house && sceneHouseId === state.house.id) syncFish(true);
    const label = (r.scenarios || []).find((s) => s.id === r.scenario);
    toast(`🐟 大肥鱼：${r.title || (label && label.label) || scenario}`, 'ok');
  } catch (e) { toast(e.message, 'err'); }
}

function removeRoomHighlight() {
  if (!roomHighlight) return;
  if (three) three.scene.remove(roomHighlight);
  roomHighlight.traverse((o) => {
    if (o.geometry) o.geometry.dispose();
    if (o.material) { const mats = Array.isArray(o.material) ? o.material : [o.material]; mats.forEach((m) => { if (m && m.dispose) m.dispose(); }); }
  });
  roomHighlight = null;
}

function updateRoomHighlight() {
  if (!three) return;
  removeRoomHighlight();
  const f = state.focus;
  if (!f || f.level !== 'room' || !state.house) return;
  const room = state.house.rooms.find((r) => r.id === f.roomId);
  const poly = room && room.polygon;
  if (!poly || poly.length < 3) return;
  const shape = new THREE.Shape();
  shape.moveTo(poly[0][0], poly[0][1]);
  for (let i = 1; i < poly.length; i++) shape.lineTo(poly[i][0], poly[i][1]);
  shape.closePath();
  const geo = new THREE.ShapeGeometry(shape);
  geo.rotateX(Math.PI / 2);
  const mat = new THREE.MeshBasicMaterial({ color: 0x2dd4bf, transparent: true, opacity: 0.22, side: THREE.DoubleSide, depthWrite: false });
  roomHighlight = new THREE.Mesh(geo, mat);
  roomHighlight.position.y = 0.035; roomHighlight.renderOrder = 12;
  three.scene.add(roomHighlight);
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geo), new THREE.LineBasicMaterial({ color: 0x5eead4, transparent: true, opacity: 0.95 }));
  roomHighlight.add(edges);
}

function makeDeviceIconSprite(icon, color) {
  try {
    const size = 128; const cv = document.createElement('canvas'); cv.width = cv.height = size;
    const ctx = cv.getContext('2d'); if (!ctx) return null;
    ctx.beginPath(); ctx.arc(64, 64, 52, 0, Math.PI * 2); ctx.fillStyle = 'rgba(7,18,32,0.88)'; ctx.fill();
    ctx.lineWidth = 6; ctx.strokeStyle = color; ctx.stroke();
    ctx.font = '60px "Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji", sans-serif';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillStyle = '#ffffff'; ctx.fillText(icon, 64, 68);
    const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace;
    const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: true, depthWrite: false });
    const sp = new THREE.Sprite(mat); sp.scale.set(0.46, 0.46, 1); sp.renderOrder = 20; return sp;
  } catch (e) { return null; }
}

function clearDeviceMarkers() {
  if (!deviceGroup) return;
  while (deviceGroup.children.length) {
    const c = deviceGroup.children.pop();
    c.traverse((o) => {
      if (o.geometry) o.geometry.dispose();
      if (o.material) {
        const mats = Array.isArray(o.material) ? o.material : [o.material];
        mats.forEach((m) => { if (m) { if (m.map) m.map.dispose(); if (m.dispose) m.dispose(); } });
      }
    });
  }
  deviceMarkerMap = new Map(); devicePickMeshes = [];
}

function syncDeviceMarkers() {
  if (!three || !state.house || sceneHouseId !== state.house.id) return;
  if (!deviceGroup) { deviceGroup = new THREE.Group(); deviceGroup.name = 'device-markers'; three.scene.add(deviceGroup); }
  clearDeviceMarkers();
  const h = state.house;
  uiDeviceList().forEach((u, idx) => {
    const r = resolveDeviceAnchor(u);
    if (!r.room || r.itemId) return; // 已有实体模型时直接聚焦模型，不再叠加标记
    const pos = markerPositionForDevice(u, r.room, h);
    const color = DEVICE_COLOR[u.category] || '#2dd4bf';
    const g = new THREE.Group();
    g.userData.deviceKey = u.key; g.userData.roomId = r.roomId; g.userData.isDeviceMarker = true; g.userData.phase = idx * 0.9;
    g.position.set(pos[0], pos[1], pos[2]);
    const ball = new THREE.Mesh(new THREE.IcosahedronGeometry(0.085, 1), new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 1.25, roughness: 0.25, metalness: 0.1 }));
    ball.userData.deviceKey = u.key; ball.userData.isDeviceMarker = true; g.add(ball);
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.16, 0.19, 28), new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.78, side: THREE.DoubleSide, depthWrite: false }));
    ring.rotation.x = -Math.PI / 2; ring.position.y = -0.02; ring.userData.isPulseRing = true; ring.userData.deviceKey = u.key; ring.userData.isDeviceMarker = true; g.add(ring);
    const sp = makeDeviceIconSprite(u.origin === 'powerlens' ? '💻' : (CATEGORY_ICON[u.category] || '🔌'), color);
    if (sp) { sp.position.y = 0.31; g.add(sp); }
    deviceGroup.add(g);
    deviceMarkerMap.set(u.key, g);
    devicePickMeshes.push(ball, ring);
  });
  updateDeviceMarkerVisibility();
  updateSelectionBox();
}

function updateDeviceMarkerVisibility() {
  if (!deviceGroup) return;
  const show = state.twinSideTab === 'devices';
  deviceGroup.visible = show;
  deviceGroup.children.forEach((g) => {
    let vis = show;
    if (state.roomFilter !== 'all' && g.userData.roomId !== state.roomFilter) vis = false;
    if (state.onlyBound) vis = false;
    g.visible = vis;
  });
}

function updateDeviceMarkers(time) {
  if (!deviceGroup) return;
  deviceGroup.children.forEach((g) => {
    const ring = g.children.find((c) => c.userData && c.userData.isPulseRing);
    if (!ring) return;
    const s = 1 + 0.14 * Math.sin(time / 520 + (g.userData.phase || 0));
    ring.scale.set(s, s, 1);
  });
}

function clearScene() {
  if (!three) return;
  cancelCameraAnim();
  if (selectionBox) { three.scene.remove(selectionBox); selectionBox = null; }
  removeRoomHighlight();
  clearDeviceMarkers();
  while (three.houseGroup.children.length) {
    const c = three.houseGroup.children.pop();
    disposeGroup(c);
  }
  labelEls = []; visiblePickMeshes = [];
  const labels = $('#room-labels'); if (labels) labels.innerHTML = '';
  sceneHouseId = null;
  fishMode = null; fishGoal = null; fishAnchorInfo = null;
  if (fishGroup) fishGroup.visible = false;
}

function showTwinLoadError(msg) {
  const empty = $('#twin-empty');
  if (!empty) return;
  empty.hidden = false;
  empty.innerHTML = `<div class="empty-ico">⚠️</div><h3>3D 场景加载失败</h3><p>${esc(msg)}</p><div class="row gap"><button class="btn primary" data-goto="studio">重新生成户型</button></div>`;
  $('#twin-loading').hidden = true;
}

async function buildScene(house) {
  if (!threeReady && !ensureThree()) return;
  clearScene();
  const empty = $('#twin-empty'); const loading = $('#twin-loading');
  if (!house) {
    empty.hidden = false; empty.innerHTML = `<div class="empty-ico">🏠</div><h3>还没有导入 3D 户型</h3><p>可以用「3D 生成」一键生成示例三居室、上传扫描 JSON / 走位视频，或直接导入 house_v1 资产包。</p><div class="row gap"><button class="btn primary" data-goto="studio">去 3D 生成</button><button class="btn ghost" id="twin-empty-import">导入 house_v1.zip</button></div><input type="file" id="twin-zip-input" accept=".zip" hidden>`;
    $('#twin-hint').style.display = 'none';
    if (fishGroup) fishGroup.visible = false;
    updateFishHud();
    return;
  }
  empty.hidden = true; $('#twin-hint').style.display = ''; loading.hidden = false;
  const base = `/media/${house.id}/`;
  try {
    const shellGltf = await loadGltf(base + house.scene.file);
    const shell = shellGltf.scene.clone(true);
    shell.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
    three.houseGroup.add(shell);
    const missing = [];
    for (const item of house.items) {
      if (!item.mesh) continue;
      let gltf;
      try { gltf = await loadGltf(base + item.mesh); } catch (e) { missing.push(item.id); continue; }
      const model = gltf.scene.clone(true);
      model.traverse((o) => {
        if (o.isMesh) {
          o.material = Array.isArray(o.material) ? o.material.map((m) => m.clone()) : o.material.clone();
          o.castShadow = true; o.receiveShadow = true; o.userData.itemId = item.id;
        }
      });
      const wrapper = new THREE.Group(); wrapper.name = 'item:' + item.id; wrapper.userData.itemId = item.id;
      wrapper.position.set(Number(item.position[0]) || 0, Number(item.position[1]) || 0, Number(item.position[2]) || 0);
      wrapper.rotation.y = THREE.MathUtils.degToRad(Number(item.rotation_y) || 0);
      wrapper.add(model); three.houseGroup.add(wrapper);
    }
    if (missing.length) console.warn('部分物品 GLB 加载失败：', missing.join(', '));
    const labelsWrap = $('#room-labels'); labelsWrap.innerHTML = ''; labelEls = [];
    for (const room of house.rooms) {
      const el = document.createElement('div'); el.className = 'room-label';
      el.innerHTML = `<span>${esc(room.name)}</span><small>${Number(room.area).toFixed(1)} m²</small>`;
      labelsWrap.appendChild(el);
      labelEls.push({ el, roomId: room.id, pos: new THREE.Vector3(room.center[0], 2.15, room.center[1]) });
    }
    sceneHouseId = house.id;
    fishMode = null; fishGoal = null;
    syncDeviceMarkers();
    syncFish(false);
    applySceneFilter();
    updateFishHud();
    if (state.focus && state.focus.level) applyFocusVisuals(false);
    else fitView('iso');
    updateLabels();
  } catch (e) {
    console.warn('3D 场景加载失败', e);
    showTwinLoadError((e && e.message) || 'GLB 加载失败');
  } finally {
    loading.hidden = true;
  }
}

function houseBounds(house) {
  let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
  for (const r of house.rooms) for (const p of r.polygon) { minX = Math.min(minX, p[0]); maxX = Math.max(maxX, p[0]); minZ = Math.min(minZ, p[1]); maxZ = Math.max(maxZ, p[1]); }
  if (!isFinite(minX)) { minX = 0; maxX = 10; minZ = 0; maxZ = 8; }
  return { cx: (minX + maxX) / 2, cz: (minZ + maxZ) / 2, span: Math.max(maxX - minX, maxZ - minZ, 5), minX, maxX, minZ, maxZ };
}

function fitView(mode) {
  if (!three || !state.house) return;
  cancelCameraAnim();
  const b = houseBounds(state.house);
  const { camera, controls } = three;
  if (mode === 'top') {
    controls.target.set(b.cx, 0, b.cz);
    camera.position.set(b.cx, b.span * 1.72 + 2.5, b.cz + 0.02);
  } else if (mode === 'orbit') {
    controls.target.set(b.cx, 0.85, b.cz);
    camera.position.set(b.cx + b.span * 1.05, b.span * 0.78 + 1.6, b.cz + b.span * 1.05);
  } else {
    controls.target.set(b.cx, 0.1, b.cz);
    camera.position.set(b.cx + b.span * 0.86, b.span * 1.52 + 3.2, b.cz + b.span * 1.12);
  }
  controls.update();
  updateLabels();
}

function updateLabels() {
  if (!three) return;
  const wrap = $('#twin-canvas-wrap'); const labels = $('#room-labels');
  if (!wrap || !labels) return;
  labels.classList.toggle('off', !state.showLabels);
  if (!state.showLabels) return;
  const w = wrap.clientWidth, h = wrap.clientHeight;
  const v = new THREE.Vector3();
  for (const L of labelEls) {
    if (state.roomFilter !== 'all' && L.roomId !== state.roomFilter) { L.el.style.display = 'none'; continue; }
    v.copy(L.pos).project(three.camera);
    if (v.z > 1 || v.z < -1 || v.x < -1.15 || v.x > 1.15 || v.y < -1.15 || v.y > 1.15) { L.el.style.display = 'none'; continue; }
    L.el.style.display = '';
    L.el.style.left = ((v.x * 0.5 + 0.5) * w) + 'px';
    L.el.style.top = ((-v.y * 0.5 + 0.5) * h) + 'px';
  }
}

function applySceneFilter() {
  if (!three) return;
  const h = state.house;
  if (!h) { visiblePickMeshes = []; updateDeviceMarkerVisibility(); updateFishVisibility(); updateRoomHighlight(); updateSelectionBox(); return; }
  const wrappers = three.houseGroup.children.filter((c) => c.userData && c.userData.itemId);
  wrappers.forEach((w) => {
    const item = h.items.find((it) => it.id === w.userData.itemId);
    if (!item) { w.visible = false; return; }
    let vis = true;
    if (state.roomFilter !== 'all' && item.room_id !== state.roomFilter) vis = false;
    if (state.onlyBound && !item.device) vis = false;
    w.visible = vis;
  });
  visiblePickMeshes = [];
  three.houseGroup.traverse((o) => {
    if (o.isMesh && o.userData && o.userData.itemId) {
      let vis = true, p = o;
      while (p && p !== three.houseGroup) { if (!p.visible) { vis = false; break; } p = p.parent; }
      if (vis) visiblePickMeshes.push(o);
    }
  });
  updateDeviceMarkerVisibility();
  updateFishVisibility();
  updateRoomHighlight();
  updateSelectionBox();
}

function pickableDeviceMeshes() {
  if (!three || !deviceGroup || !deviceGroup.visible) return [];
  return devicePickMeshes.filter((m) => {
    let p = m;
    while (p && p !== three.scene) { if (!p.visible) return false; p = p.parent; }
    return true;
  });
}

function raycastAt(e) {
  if (!three) return null;
  const canvas = three.renderer.domElement; const rect = canvas.getBoundingClientRect();
  if (rect.width < 1 || rect.height < 1) return null;
  three.pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
  three.pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
  three.raycaster.setFromCamera(three.pointer, three.camera);
  const fishPick = fishGroup && fishGroup.visible ? fishPickMeshes : [];
  const picks = fishPick.concat(pickableDeviceMeshes(), visiblePickMeshes);
  const hits = three.raycaster.intersectObjects(picks, false);
  return hits.length ? hits[0] : null;
}

function pickAt(e) {
  const hit = raycastAt(e);
  if (!hit) return;
  let o = hit.object;
  while (o && !(o.userData && (o.userData.isFish || o.userData.itemId || o.userData.deviceKey))) o = o.parent;
  if (!o) return;
  if (o.userData.isFish) { focusFish(); return; }
  if (o.userData.deviceKey) { focusDeviceByKey(o.userData.deviceKey); return; }
  if (o.userData.itemId) activateItem(o.userData.itemId);
}

function selectionTarget() {
  if (!three) return null;
  const f = state.focus;
  if (f && f.level === 'device') {
    if (f.itemId) {
      const w = three.houseGroup.children.find((c) => c.userData && c.userData.itemId === f.itemId && c.visible);
      if (w) return w;
    }
    const marker = deviceMarkerMap.get(f.key);
    if (marker && marker.visible && deviceGroup && deviceGroup.visible) return marker;
  }
  if (state.selectedItemId) {
    const w = three.houseGroup.children.find((c) => c.userData && c.userData.itemId === state.selectedItemId && c.visible);
    if (w) return w;
  }
  return null;
}

function updateSelectionBox() {
  if (!three) return;
  if (selectionBox) {
    three.scene.remove(selectionBox);
    if (selectionBox.geometry) selectionBox.geometry.dispose();
    if (selectionBox.material) selectionBox.material.dispose();
    selectionBox = null;
  }
  const target = selectionTarget();
  if (!target) return;
  selectionBox = new THREE.BoxHelper(target, 0x2dd4bf);
  selectionBox.material.depthTest = false; selectionBox.material.transparent = true; selectionBox.material.opacity = 0.95; selectionBox.renderOrder = 999;
  three.scene.add(selectionBox);
}

/* ============================================================ SSE */
let es = null;
function connectSSE() {
  try {
    es = new EventSource('/api/events');
    es.addEventListener('hello', () => { state.online = true; });
    es.addEventListener('message', (ev) => {
      try { const msg = JSON.parse(ev.data); scheduleRefresh(msg.type, msg.data); } catch (e) { /* ignore */ }
    });
    es.onerror = () => { state.online = false; };
  } catch (e) { /* 忽略，轮询兜底 */ }
}

/* ============================================================ static events */
function wireStaticEvents() {
  $('#nav').addEventListener('click', (e) => { const b = e.target.closest('button[data-tab]'); if (b) switchTab(b.dataset.tab); });
  document.addEventListener('click', async (e) => {
    const goto = e.target.closest('[data-goto]');
    if (goto) { switchTab(goto.dataset.goto); return; }
    const gotoTab = e.target.closest('[data-goto-tab]');
    if (gotoTab) { switchTab(gotoTab.dataset.gotoTab); return; }

    // ---- 3D 设备聚焦 / 侧栏设备页签 / 定位入口
    const sideTabBtn = e.target.closest('[data-twin-side-tab]');
    if (sideTabBtn) {
      const st = sideTabBtn.dataset.twinSideTab;
      state.twinSideTab = st === 'devices' ? 'devices' : st === 'fish' ? 'fish' : 'items';
      renderTwinSide();
      updateDeviceMarkerVisibility();
      syncDeviceMarkers();
      if (state.twinSideTab === 'fish') { syncFish(false); updateFishVisibility(); }
      return;
    }
    const fishScenBtn = e.target.closest('[data-fish-scenario]');
    if (fishScenBtn) { setFishScenario(fishScenBtn.dataset.fishScenario); return; }
    const fishFocusBtn = e.target.closest('[data-fish-focus]');
    if (fishFocusBtn) { focusFish(); return; }
    const fishSideBtn = e.target.closest('[data-fish-side]');
    if (fishSideBtn) {
      if (state.tab !== 'twin') switchTab('twin');
      state.twinSideTab = 'fish';
      renderTwinSide(); updateDeviceMarkerVisibility(); updateFishVisibility();
      return;
    }
    const focusDev = e.target.closest('[data-focus-device]');
    if (focusDev) {
      focusDeviceByKey(focusDev.dataset.focusDevice);
      return;
    }
    const deviceBack = e.target.closest('[data-device-back]');
    if (deviceBack) {
      state.focus = null; state.selectedDeviceKey = null;
      state.selectedItemId = null;
      if (state.twinSideTab === 'devices') state.twinSideTab = 'devices';
      renderTwinSide(); updateRoomHighlight(); updateSelectionBox();
      return;
    }
    const locateDev = e.target.closest('[data-locate-device]');
    if (locateDev) { focusDeviceByKey(locateDev.dataset.locateDevice, { reset: true }); return; }
    const locatePc = e.target.closest('[data-locate-pc]');
    if (locatePc) {
      await refreshPcCluster();
      const key = 'pc:' + locatePc.dataset.locatePc;
      if (!uiDeviceByKey(key)) { toast('设备节点尚未就绪，请稍后再试', 'err'); return; }
      focusDeviceByKey(key, { reset: true });
      return;
    }

    // ---- 平台卡片
    const pSave = e.target.closest('[data-platform-save]');
    if (pSave) {
      const card = pSave.closest('[data-platform-card]'); const pid = pSave.dataset.platformSave; const cfg = readConfigFields(card);
      showBusy(pSave, true, '保存中…');
      try {
        const r = await api(`/api/platforms/${pid}`, { method: 'POST', json: { config: cfg, enabled: true } });
        toast(`已保存并启用：${r.platform.meta.name}`, 'ok');
        await refreshPlatforms(); await refreshDevices(true, 'platform');
      } catch (err) { toast(err.message, 'err'); }
      finally { showBusy(pSave, false); }
      return;
    }
    const pTest = e.target.closest('[data-platform-test]');
    if (pTest) {
      const card = pTest.closest('[data-platform-card]'); const pid = pTest.dataset.platformTest; const cfg = readConfigFields(card);
      showBusy(pTest, true, '测试中…');
      try { const r = await api(`/api/platforms/${pid}/test`, { method: 'POST', json: { config: cfg } }); setTestResult(card, r.ok, r.message); }
      catch (err) { setTestResult(card, false, err.message); }
      finally { showBusy(pTest, false); }
      return;
    }
    const pOauth = e.target.closest('[data-platform-oauth]');
    if (pOauth) {
      const pid = pOauth.dataset.platformOauth;
      try {
        const r = await api(`/api/platforms/${pid}/authorize_url`);
        window.open(r.url, '_blank', 'noopener');
        toast('已打开授权页，完成授权后平台会自动启用', 'ok');
      } catch (err) { toast(err.message, 'err'); }
      return;
    }
    const pDisable = e.target.closest('[data-platform-disable]');
    if (pDisable) {
      const pid = pDisable.dataset.platformDisable;
      try { await api(`/api/platforms/${pid}`, { method: 'POST', json: { enabled: false } }); toast('已停用该平台', 'ok'); await refreshPlatforms(); await refreshDevices(true, 'platform'); }
      catch (err) { toast(err.message, 'err'); }
      return;
    }

    // ---- 3D AI 服务卡片
    const vSave = e.target.closest('[data-provider-save]');
    if (vSave) {
      const card = vSave.closest('[data-provider-card]'); const pid = vSave.dataset.providerSave; const cfg = readConfigFields(card);
      showBusy(vSave, true, '保存中…');
      try { const r = await api(`/api/ai/providers/${pid}`, { method: 'POST', json: { config: cfg, enabled: true } }); toast(`已保存：${r.provider.name}`, 'ok'); await refreshProviders(); }
      catch (err) { toast(err.message, 'err'); }
      finally { showBusy(vSave, false); }
      return;
    }
    const vTest = e.target.closest('[data-provider-test]');
    if (vTest) {
      const card = vTest.closest('[data-provider-card]'); const pid = vTest.dataset.providerTest; const cfg = readConfigFields(card);
      showBusy(vTest, true, '连接中…');
      try { const r = await api(`/api/ai/providers/${pid}/test`, { method: 'POST', json: { config: cfg } }); setTestResult(card, r.ok, r.message); }
      catch (err) { setTestResult(card, false, err.message); }
      finally { showBusy(vTest, false); }
      return;
    }
    const vDisable = e.target.closest('[data-provider-disable]');
    if (vDisable) {
      const pid = vDisable.dataset.providerDisable;
      try { await api(`/api/ai/providers/${pid}`, { method: 'POST', json: { enabled: false } }); toast('已停用该 3D 服务', 'ok'); await refreshProviders(); }
      catch (err) { toast(err.message, 'err'); }
      return;
    }

    // ---- 3D 生成
    const kindBtn = e.target.closest('#studio-kind button');
    if (kindBtn) { state.studio.kind = kindBtn.dataset.kind; renderStudio(); return; }
    if (e.target.closest('#studio-start')) { startStudioJob(); return; }
    if (e.target.closest('#studio-scan-example')) {
      try { state.studio.scanPayload = await api('/api/house/scan-example.json'); state.studio.scanName = 'scan-example.json（示例）'; toast('已载入示例扫描 JSON', 'ok'); renderStudio(); }
      catch (err) { toast(err.message, 'err'); }
      return;
    }
    const jobRow = e.target.closest('[data-job-id]');
    if (jobRow) {
      const id = jobRow.dataset.jobId;
      try { const job = await api('/api/ai/jobs/' + encodeURIComponent(id)); state.studio.currentJob = job; if (job.status === 'done' || job.status === 'failed') state.studio.watchingJobId = null; else state.studio.watchingJobId = job.id; renderStudio(); }
      catch (err) { toast(err.message, 'err'); }
      return;
    }
    const jobImport = e.target.closest('[data-job-import]');
    if (jobImport) {
      const id = jobImport.dataset.jobImport;
      showBusy(jobImport, true, '导入中…');
      try {
        const r = await api(`/api/ai/jobs/${encodeURIComponent(id)}/import`, { method: 'POST' });
        toast(`已导入户型「${r.house.name}」：${r.house.stats.rooms} 个房间 · ${r.house.stats.items} 件物品`, 'ok');
        state.selectedItemId = null; state.roomFilter = 'all';
        await refreshHouse(); await refreshDevices(true, 'control');
        switchTab('twin');
      } catch (err) { toast(err.message, 'err'); showBusy(jobImport, false); }
      return;
    }
    if (e.target.closest('#studio-zip-import')) {
      const f = $('#studio-zip-file').files && $('#studio-zip-file').files[0];
      if (!f) { toast('请先选择一个 house_v1 .zip 文件', 'err'); return; }
      const btn = e.target.closest('#studio-zip-import'); showBusy(btn, true, '校验中…');
      try { const buf = await f.arrayBuffer(); const r = await importZipBytes(buf); toast(`导入成功：${r.house.name}`, 'ok'); state.selectedItemId = null; state.roomFilter = 'all'; await refreshHouse(); await refreshDevices(true, 'control'); switchTab('twin'); }
      catch (err) { toast(err.message, 'err'); }
      finally { showBusy(btn, false); }
      return;
    }

    // ---- 3D 全屋侧栏
    const roomBtn = e.target.closest('[data-twin-room]');
    if (roomBtn) {
      state.roomFilter = roomBtn.dataset.twinRoom;
      state.focus = null; state.selectedDeviceKey = null;
      renderTwinSide(); updateRoomHighlight(); updateSelectionBox();
      return;
    }
    const itemRow = e.target.closest('[data-item-select]');
    if (itemRow) { activateItem(itemRow.dataset.itemSelect, { keepTab: true }); return; }
    if (e.target.closest('[data-item-close]')) { state.selectedItemId = null; if (state.focus && state.focus.type === 'item') clearFocus(); renderTwinSide(); return; }
    const bindBtn = e.target.closest('[data-bind-btn]');
    if (bindBtn) { bindItemAction(bindBtn.dataset.bindBtn); return; }
    const unbindBtn = e.target.closest('[data-unbind-btn]');
    if (unbindBtn) {
      try { await api(`/api/house/items/${encodeURIComponent(unbindBtn.dataset.unbindBtn)}/unbind`, { method: 'POST', json: {} }); toast('已解绑', 'ok'); await refreshDevices(true, 'control'); await refreshHouse(); }
      catch (err) { toast(err.message, 'err'); }
      return;
    }
    const viewBtn = e.target.closest('#twin-view-btns button');
    if (viewBtn) {
      const mode = viewBtn.dataset.view === 'reset' ? 'iso' : viewBtn.dataset.view;
      $$('#twin-view-btns button').forEach((b) => b.classList.toggle('active', b === viewBtn));
      state.focus = null; state.selectedDeviceKey = null;
      updateRoomHighlight(); updateSelectionBox();
      fitView(mode);
      renderTwinSide();
      return;
    }
    if (e.target.closest('#twin-empty-import')) { const inp = $('#twin-zip-input'); if (inp) inp.click(); return; }
  });

  // change 事件委托：开关 / 文件 / 筛选
  document.addEventListener('change', async (e) => {
    const t = e.target;
    if (t.matches('[data-platform-toggle]')) {
      const pid = t.dataset.platformToggle; const card = t.closest('[data-platform-card]');
      if (t.checked) {
        try { const r = await api(`/api/platforms/${pid}`, { method: 'POST', json: { config: readConfigFields(card), enabled: true } }); toast(`已启用：${r.platform.meta.name}`, 'ok'); await refreshPlatforms(); await refreshDevices(true, 'platform'); }
        catch (err) { toast(err.message, 'err'); t.checked = false; }
      } else {
        try { await api(`/api/platforms/${pid}`, { method: 'POST', json: { enabled: false } }); toast('已停用该平台', 'ok'); await refreshPlatforms(); await refreshDevices(true, 'platform'); }
        catch (err) { toast(err.message, 'err'); t.checked = true; }
      }
      return;
    }
    if (t.matches('[data-provider-toggle]')) {
      const pid = t.dataset.providerToggle; const card = t.closest('[data-provider-card]');
      if (t.checked) {
        try { await api(`/api/ai/providers/${pid}`, { method: 'POST', json: { config: readConfigFields(card), enabled: true } }); toast('已启用该 3D 服务', 'ok'); await refreshProviders(); }
        catch (err) { toast(err.message, 'err'); t.checked = false; }
      } else {
        try { await api(`/api/ai/providers/${pid}`, { method: 'POST', json: { enabled: false } }); toast('已停用该 3D 服务', 'ok'); await refreshProviders(); }
        catch (err) { toast(err.message, 'err'); t.checked = true; }
      }
      return;
    }
    if (t.id === 'studio-provider') { state.studio.provider = t.value; return; }
    if (t.id === 'studio-scan-file') {
      const f = t.files && t.files[0]; if (!f) return;
      try { const payload = JSON.parse(await f.text()); if (!payload || !Array.isArray(payload.rooms)) throw new Error('缺少 rooms 数组'); state.studio.scanPayload = payload; state.studio.scanName = f.name; toast(`已读取扫描 JSON：${f.name}`, 'ok'); renderStudio(); }
      catch (err) { state.studio.scanPayload = null; state.studio.scanName = ''; toast('扫描 JSON 解析失败：' + err.message, 'err'); renderStudio(); }
      return;
    }
    if (t.id === 'studio-video-file') {
      const f = t.files && t.files[0]; if (!f) return;
      state.studio.videoFile = f; state.studio.videoName = f.name; renderStudio(); return;
    }
    if (t.id === 'twin-zip-input') {
      const f = t.files && t.files[0]; if (!f) return;
      try { const r = await importZipBytes(await f.arrayBuffer()); toast(`导入成功：${r.house.name}`, 'ok'); state.selectedItemId = null; state.roomFilter = 'all'; await refreshHouse(); await refreshDevices(true, 'control'); }
      catch (err) { toast(err.message, 'err'); }
      return;
    }
    if (t.id === 'twin-show-labels') { state.showLabels = t.checked; updateLabels(); return; }
    if (t.id === 'twin-only-bound') { state.onlyBound = t.checked; applySceneFilter(); updateSelectionBox(); return; }
    if (t.id === 'dev-platform-filter') { state.devFilters.platform = t.value; renderDevices(); return; }
    if (t.id === 'dev-category-filter') { state.devFilters.category = t.value; renderDevices(); return; }
  });

  $('#dev-search').addEventListener('input', (e) => { state.devFilters.search = e.target.value; renderDevices(); });
  window.addEventListener('resize', () => { scheduleResize(); });
}

/* ============================================================ boot */
async function boot() {
  wireStaticEvents();
  try {
    const meta = await api('/api/meta');
    state.capabilities = meta.capabilities || {};
  } catch (e) { /* 使用空能力表 */ }
  await Promise.all([refreshPlatforms(), refreshProviders(), refreshDevices(true, 'init'), refreshJobs(), refreshHouse(), refreshPcCluster(), refreshFishState()]);
  if (!state.house) { /* 首次启动：不自动导入，保持空状态，由用户点击生成 */ }
  ensureThree();
  if (threeReady && state.house && sceneHouseId === state.house.id) syncFish(false);
  updateFishHud();
  connectSSE();
  renderTopChips();
  if (state.tab === 'dashboard') renderDashboard();
  setInterval(tickJobWatch, 650);
  setInterval(() => { if (!touchBusy && state.tab === 'dashboard') { refreshDevices(true, 'poll').catch(() => {}); } }, 5000);
  setInterval(() => { if (!touchBusy && state.tab === 'dashboard') refreshPcCard(); }, 2000);
  setInterval(() => {
    if (touchBusy) return;
    if (state.tab === 'twin' || state.tab === 'power') refreshPcCluster();
    if (state.tab === 'twin') refreshFishState();
  }, 2500);
  window.HomeLensDebug = {
    getCamera: () => (three ? { pos: three.camera.position.toArray(), target: three.controls.target.toArray() } : null),
    getFocus: () => (state.focus ? { ...state.focus } : null),
    getThreeInfo: () => (three ? { ready: threeReady, sceneHouseId, markerCount: deviceMarkerMap.size, highlight: !!roomHighlight, selection: !!selectionBox, fishVisible: !!(fishGroup && fishGroup.visible), fishMode } : null),
    getFish: () => ({
      state: state.fish, anchor: fishAnchorInfo,
      position: fishGroup ? fishGroup.position.toArray() : null,
      rotationY: fishGroup ? fishGroup.rotation.y : null,
      visible: fishGroup ? fishGroup.visible : false,
      uiKey: fishUiKey,
    }),
    setFishScenario: (id) => setFishScenario(id),
    refreshFish: () => refreshFishState(),
    focusFish: () => focusFish(),
    getPhoneSummary: () => (state.pcCluster && state.pcCluster.summary && state.pcCluster.summary.phone) || null,
    getPcCluster: () => state.pcCluster,
  };
}

boot().catch((e) => { console.warn('初始化失败', e); });