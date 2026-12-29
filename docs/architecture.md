# 架构说明（Architecture）

HomeLens 是一个**单进程、本机运行、浏览器访问**的全屋数字孪生与智能家居控制系统：

- 后端：Python 3.10+（`ThreadingHTTPServer` + `threading` + `json` + `urllib`），除内嵌 PowerLens 采集器使用 `psutil` 外无其它第三方运行依赖；`psutil` 缺失时内嵌 PowerLens 自动降级为不可用，其它模块照常运行。
- 前端：无构建步骤的单页应用（`index.html` + `style.css` + ES Module `app.js` + 内嵌 PowerLens 的 `power.js` / `power.css`），Three.js r170 与 `OrbitControls`、`GLTFLoader`、`BufferGeometryUtils` 以 vendor 形式内置，离线可用。
- 实时性：设备/平台/户型/任务变更走事件总线 → SSE `/api/events` 推给浏览器，前端做 120 ms 防抖合并，遥控指令、外部 API 更改、生成任务进度都能自动刷新。

## 1. 分层与数据流

```
┌──────────────────────────── 浏览器（web/）────────────────────────────┐
│ index.html · style.css · static/app.js（ES Module）· power.js/css      │
│  总览 │ 3D 全屋(Three.js) │ 设备 │ 功耗 / 性能 │ 接入中心 │ 3D 生成     │
└───────▲───────────────────────────────────────────────┬───────────────┘
        │ SSE /api/events（hello + 5 类事件）             │ fetch REST API
┌───────┴───────────────────────────────────────────────▼───────────────┐
│ server.py  ThreadingHTTPServer                                        │
│  静态资源 /static/*  ·  户型媒体 /media/<house-id>/*  ·  REST /api/*   │
│  统一错误映射：400/404/502/500 + {ok:false,error,details?}            │
└───────┬───────────────────────────┬───────────────────────┬───────────┘
        │                           │                       │
┌───────▼─────────┐   ┌─────────────▼──────────┐  ┌─────────▼───────────┐
│ core.HomeCore   │   │ twin3d.HouseManager    │  │ ai / jobs           │
│  设备统一模型    │   │  house_v1 导入/导出     │  │  ProviderRegistry   │
│  平台启停/轮询   │   │  物品↔设备绑定          │  │  JobManager（队列）  │
│  控制/能力校验   │   │  GLB 校验 / 预览 PNG    │  │  MCPClient ──► 外部 │
│  Store / EventBus│  │                        │  │            3D AI MCP │
└───────┬─────────┘   └───────────┬────────────┘  └─────────────────────┘
        │ PlatformAdapter SDK     │ house-package 文件
┌───────▼──────────────────┐  ┌───▼────────────────────────────────────┐
│ adapters/                │  │ <data>/houses/<house-id>/              │
│  demo │ ha │ haier │     │  │   manifest.json floorplan.json         │
│  powerlens │ (自定义扩展) │  │   objects/objects.json + *.glb         │
└───────┬──────────────────┘  └────────────────────────────────────────┘
        │ services={"power": PowerService}（内嵌本机节点）
┌───────▼───────────────────────────────────────────────────────────────┐
│ powerlens.PowerService（进程内常驻，不占额外端口）                      │
│  Collector 采样线程 ── 环形历史 ── SSE 订阅队列 ──► /api/powerlens/*   │
│  LanManager：UDP 48770 信标 + 拉取对端 /api/snapshot 聚合多节点        │
└───────────────────────────────────────────────────────────────────────┘
```

**核心设计原则：核心层不认识任何品牌。** 所有适配器把各平台协议翻译为 `core/models.py` 的 `Device` + 统一能力词汇表；3D 场景中的「物品（Item）」**先于设备存在**，设备通过 `bindings` 绑定到物品上——所以没有接任何智能家居平台时，3D 户型、物品、平面预览与本地 PowerLens 照常可用。

## 2. 目录与模块职责

| 路径 | 职责 |
| --- | --- |
| `homelens/server.py` | `App` 组装 `Store`/`EventBus`/`HomeCore`/`HouseManager`/`ProviderRegistry`/`JobManager`；HTTP 路由、raw body 上传、zip 流式返回、SSE、静态文件与路径安全 |
| `homelens/core/models.py` | `CAPABILITY_SPECS`、`CATEGORY_LABELS`、`validate_value()`、`Device` / `Room` / `Item` 数据类、领域异常 |
| `homelens/core/manager.py` | `HomeCore`：构建适配器实例、`set_platform`（保存+启停）、`test_platform`、OAuth 起始/回调、每个已启用平台由 `HomeCore` 的轮询循环按 `poll_interval`（默认 2.0 s，对应 `ps.next_poll_at`）调度拉取、逐平台异常隔离、`list_devices`（聚合 + 摘要 + 重复设备检测）、`execute`（校验 → 适配器执行并返回状态补丁 → 合并状态 → 发布事件） |
| `homelens/core/store.py` | `data_dir` 布局与原子写 JSON（`mkstemp`+`fsync`+`os.replace`）、`config.json`、`current_house.json`、`houses/`、`jobs/`、`samples/`、`uploads/` |
| `homelens/core/bus.py` | 线程安全 `EventBus`：每订阅者一个有界队列（满时丢最旧），保留最近 200 条历史 |
| `homelens/adapters/base.py` | `PlatformAdapter` SDK：`meta: AdapterMeta`、`ConfigField`、`AdapterContext`（`save_config` 用于 OAuth token 回写）、生命周期钩子 `start/stop/poll/execute`、`test()`、`begin_oauth()/handle_oauth_callback()`、`refresh()` |
| `homelens/adapters/*.py` | 四个内置适配器（详见 §4） |
| `homelens/powerlens/service.py` | `PowerService`：状态目录 `<data>/powerlens`、Collector + LanManager、`snapshot/history/info/cluster/set_interval/add_peer/remove_peer/scan/local_device_snapshot`；`psutil` 缺失时 `available=False` 降级 |
| `homelens/powerlens/collector.py` `lan.py` `platforms.py` `config.py` | 内嵌的 PowerLens 采集内核：采样线程/历史/订阅、UDP 发现与聚合、平台与保真度识别、电价与状态目录（`set_state_dir` 避免写死路径） |
| `homelens/powerlens/power/*` `providers/*` | 功耗模型（manager / estimator / battery / rapl）与各硬件采集器（cpu / memory / disk / network / gpu / thermal / processes），来自独立版 PowerLens v0.1.0 |
| `homelens/twin3d/schema.py` | `house_v1` 常量与校验（`validate_manifest/floorplan/objects`）、`PackageError(errors=[...])` |
| `homelens/twin3d/glb.py` | 纯 Python GLB 解析/写出：`inspect_glb()` 校验魔数、版本、分块、JSON、accessor 统计三角形/材质/节点 |
| `homelens/twin3d/furniture.py` | 按 `category` 程序化生成低多边形 L2 家具 GLB（sofa/bed/table/chair/coffee_table/tv/ac/fridge/lamp/wardrobe/sink/toilet/shower/counter/nightstand/desk/plant/washing_machine/water_heater/bookshelf/default） |
| `homelens/twin3d/shell.py` | 由房间多边形 + 墙体数据挤出地板、内外墙、门窗洞口，输出 `scene/house.glb` |
| `homelens/twin3d/preview.py` | 纯 Python 写 PNG 顶视预览（房间底色、墙线、物品色块与名称） |
| `homelens/twin3d/sample.py` | 示例三居室（9 m × 7 m，5 房间 23 物品 63 ㎡）、`apartment_layout()`、`example_scan_payload()`、`build_sample_package()` |
| `homelens/twin3d/package.py` | `HouseManager`：`import_zip`（内存 + 磁盘双重校验、解压白名单、原子替换）、`export_zip`、`bind/unbind`、`reset_sample`、`house_payload`（含 `device_ids`、`device` 解析、`bound_count`）、公共事件 `house_changed` |
| `homelens/ai/mcp_client.py` | MCP Streamable HTTP + JSON-RPC 2.0 客户端：`initialize` → `notifications/initialized` → `tools/list` → `tools/call`，维护 `Mcp-Session-Id`、兼容 `application/json` 与 `text/event-stream` 响应、404 自动重连重试、工具 `isError` 抛 `MCPToolError`、`content` 内嵌 JSON 提取、base64 解码辅助 |
| `homelens/ai/mock_mcp_server.py` | 本地 Mock 3D MCP Server（ThreadingHTTPServer），工具 `generate_object`、`analyze_walkthrough`，可单独 `python -m homelens mock-mcp` 启动 |
| `homelens/ai/providers.py` | `ProviderRegistry`：`builtin`（内置程序化）、`mock_mcp`（自动拉起 Mock）、`custom_mcp`；保存配置（secret 掩码）、`test_provider`（MCP 连接并列工具）、`providers_changed` 事件 |
| `homelens/ai/pipeline.py` | `JobManager`：任务持久化与重启恢复（中断任务标 failed）、后台线程执行管线、进度/日志、打包 `house_v1.zip`、预览 PNG、`public_job`、`job_updated` 事件 |
| `homelens/web/static/app.js` | 状态与 SSE 调度、六个页签渲染、设备控件原地同步（不打断拖动滑块）、Three.js 场景（GLTFLoader、Raycaster 拾取、BoxHelper 选中框、房间标签投影、iso/top 视角）、3D 生成工作台轮询、总览「电脑功耗与性能」卡片（2 s 轮询）与 `data-goto-tab` 跳转 |
| `homelens/web/static/power.js` `power.css` | 内嵌 PowerLens 前端：API 基址切到 `/api/powerlens`、SSE 消费、暴露 `window.HomeLensPower.refresh()`；样式全部作用域在 `#page-power` 内，不与 HomeLens 样式/ID 冲突 |

## 3. 核心数据模型

### 3.1 设备与能力

- 设备 ID 全局唯一：`<platform>:<native_id>`，如 `demo:living_light`、`ha:light.living_light`。
- 控制类能力（`control: true`）：`on_off`(bool，**仅接受布尔值**，`0/1` 会报 `CapabilityError`)、`brightness`(int 0–100)、`color_temp`(int 2000–6500 K)、`target_temp`(float 5–35 ℃)、`hvac_mode`(off/cool/heat/auto/dry/fan)、`fan_speed`(auto/low/medium/high)、`swing`(bool)、`position`(int 0–100)、`volume`(int 0–100)、`lock`(bool)、`mode`(auto/manual/cleaning/docked/eco/sleep/boost)。
- 只读遥测（`control: false`）：`power_w`、`energy_kwh`、`temperature`、`humidity`、`pm25`、`battery`(0–100)。
- 类别（`CATEGORY_LABELS`）：`light` 灯光、`climate` 空调/温控、`curtain` 窗帘、`switch` 开关、`plug` 插座、`sensor` 传感器、`lock` 门锁、`purifier` 净化器、`appliance` 家电、`media` 影音、`vacuum` 扫地机、`computer` 电脑/节点、`gateway` 网关、`other` 其他。
- `Device.state` 里只暴露已声明能力对应的字段（`public_state()`）；`vendor_extras` 保留厂商私有信息。

### 3.2 领域异常与 HTTP 状态映射

| 异常 | 来源 | HTTP |
| --- | --- | --- |
| `PackageError`（带 `errors: list[str]`） | 户型包校验 | 400 + `details` |
| `CapabilityError` / `ValueError` | 参数、能力值 | 400 |
| `PlatformNotFound` / `DeviceNotFound` / `KeyError` | 对象不存在 | 404 |
| `AdapterExecutionError` / `MCPError`（含 `MCPConnectionError`、`MCPToolError`） / `HttpError`（上游非 2xx） / `HttpConnectionError` | 上游/适配器失败 | 502 |
| 其它未捕获异常 | 内部错误 | 500（服务端打印 traceback） |

## 4. 平台适配器

每个适配器一个 `AdapterMeta`（`id/name/vendor/description/transport/config_fields/...`），前端「接入中心」根据 `config_fields` 动态渲染表单（`text/password/url/number/bool/select/textarea`，`secret: true` 的字段永不回显明文）。

| ID | 传输 | 关键实现 |
| --- | --- | --- |
| `demo` | virtual | 12 台设备覆盖客厅/主卧/次卧/厨房/卫生间；无配置；`living_light` 功率按 `2.0 + brightness*0.22` 计算；`living_ac` 逐档功率；总功耗 = 各设备 `power_w` 之和（初始 2021.0 W，9 个功耗来源）；停用后立即从聚合中移除 |
| `ha` | bridge | 通过 `/api/states` 拉取实体并按域映射：`light`（on/off、brightness 0-255→0-100、color_temp）、`climate`（hvac_mode、`heat_cool`→`auto`、target_temp、fan_speed）、`switch`、`cover`、`lock`、`fan`、`media_player`、`vacuum`、部分 `sensor`（device_class/单位匹配 temperature、humidity、pm25、power、energy、battery，无法识别的 sensor 丢弃）；控制走 `/api/services/<domain>/<service>`；`include_domains` / `exclude_entities` 可配；401 给出检查令牌提示；需长期访问令牌 |
| `haier` | cloud | 按厂商开放平台语义实现 OAuth2 授权码流程：`begin_oauth` 生成 `state`（600 s 过期）与授权 URL → 回调 `complete_oauth` 换 token 并自动启用 → 设备列表/属性映射（`id/deviceId/device_id/mac`，`category ac → climate`，status/properties 平铺合并）→ 控制下发；API 401 时用 `refresh_token` 强制刷新并重试一次；未配置必填字段、未授权都有明确中文错误 |
| `powerlens` | local | `hosts` 列表（`ip[:port]` 或 URL）或 `discover: true` 通过 UDP 广播发现局域网 PowerLens 节点；`/api/snapshot` 拉取（`host.name`、`power.total_w/mode`、`cpu.percent/temp_c`、`network.down_mbps/up_mbps` 等）；呈现为只读 `computer` 类设备，功耗并入全屋总功耗，**不依赖任何云平台**。v0.3.0 起通过 `AdapterContext.services["power"]` 注入内嵌服务，启用即自动包含「本机电脑 · <节点名>」节点（`vendor_extras.embedded=True`） |

### 4.1 新增一个平台适配器（以格力 / 米家 / 华为 / HomeKit 为例）

1. 在 `homelens/adapters/` 新建 `gree.py`，定义 `meta = AdapterMeta(id="gree", name="格力...", transport="cloud"|"local"|"bridge", config_fields=[...], ...)`。
2. 继承 `PlatformAdapter`，实现 `poll()` 返回 `list[Device]`（用 `validate_value` 认可的取值）与 `execute(device_id, capability, value)`；需要 OAuth 则实现 `begin_oauth` / `handle_oauth_callback` 并设 `supports_oauth=True`、`requires_credentials=True`。
3. 在 `adapters/registry.py` 的 `BUILTIN_ADAPTERS` 里登记类即可——**核心、服务端、前端无需改动**：接入中心会自动出现新卡片并按其 `config_fields` 渲染表单；也可直接复用 `ha` 适配器通过 Home Assistant 覆盖米家（官方集成）、格力、Matter 等。
4. 在 `tests/` 加一个假 HTTP 服务（参考 `tests/test_adapters_http.py` 的 `FakeHTTP`）覆盖映射、控制与错误分支。

### 4.2 内嵌 PowerLens（`homelens/powerlens/`）

- **组装**：`HomeLensApp` 创建 `PowerService(<data>/powerlens, interval, lan, udp_port)`，把 `{"power": power}` 作为 `services` 传给 `HomeCore` → `AdapterContext`；HTTP 服务器绑定端口后 `attach_powerlens_port(port)` 再 `start()`（这样 LAN 节点对外通告的 `http_port` 是真实端口），关闭时 `stop()`。
- **对外接口**：`/api/powerlens/{snapshot,history,info,cluster,stream}` 与 `POST interval|peers|scan`、`DELETE peers`（见 README §8）；根路径 `/api/snapshot`、`/api/info` 作为兼容别名，返回结构与独立版 PowerLens 一致（`/api/info` 的 `app == "PowerLens"`），因此旧版 PowerLens 的扫描器能把它当作普通节点发现。SSE `/api/powerlens/stream` 每个采样周期写一条 `data: <snapshot>`，用订阅队列 `collector.subscribe()` 推送给每个连接。
- **局域网**：`LanManager` 与独立版共用协议：UDP 48770 信标 + 主动拉取对端 `/api/snapshot`；`cluster()` 汇总本机与对端（`is_self` 标记本机），返回 `summary`（设备数、在线数、总功耗、平均/峰值 CPU、内存、网络、今日 Wh、电费、最高温）与 `devices`/`peers`/`history`。同一局域网内多个 HomeLens 节点可互相发现并合并总功耗（已实测两节点互见）。
- **生命周期与降级**：`--no-powerlens`（`start_powerlens=False`）时不创建服务，`/api/powerlens/snapshot|history|interval|peers|scan|stream` 返回 503，`/info` 与 `/cluster` 返回 `available:false` 的空结构，`/api/health` 的 `powerlens_available=false`；`psutil` 缺失同样走此降级路径，页面显示「不可用」提示。
- **前端隔离**：PowerLens 原 `style.css` 经作用域化（`:root` → `#page-power`、`main` → `#page-power .pl-main`、递归 `@media`）并追加内嵌排版覆盖；原 `app.js` 只替换 API 基址、追加「内嵌」标识并暴露 `HomeLensPower.refresh`。切到「功耗 / 性能」页签时 `app.js` 调 `refresh()` 并派发 `resize` 让隐藏期间宽度为 0 的 Canvas 重新测量。

---

## 5. 事件总线与 SSE

`GET /api/events` 先发送 `event: hello`（含 `version`、`ts`），之后每条事件为 `event: message`，`data` 为 `{type, data, ts}`：

| 事件 `type` | 触发时机 | `data` 摘要 |
| --- | --- | --- |
| `platforms_changed` | 适配器状态变化 / 启停 | `{platform, status?, enabled?, error?}` |
| `devices_changed` | 轮询、控制成功、平台启停 | `{reason: poll|control|platform|poll_error, platform?, device?}` |
| `house_changed` | 导入、绑定、解绑、复位 | `{house_id, reason: import|bind|unbind|reset, item?}` |
| `providers_changed` | 3D AI 服务配置/测试 | `{provider}` |
| `job_updated` | 任务入队与每个进度节点 | `{job_id, status, progress}` |

前端 `scheduleRefresh/flushRefresh`（120 ms 防抖聚合）：`platforms_changed` → 刷新平台卡片；`job_updated` → 只轮询该任务；`devices_changed`（`reason == control` 等）在设备页做「全量字段刷新 + 控件原地同步」，不重建 DOM，避免拖动滑块被重置；总览页另有 5 s 兜底轮询。

## 6. 控制写入与状态刷新链路

```
前端控件 change → POST /api/devices/<enc id>/control {cap: value}
  → HomeCore.execute：get_device → validate_value(cap, value) → adapter.execute（返回状态补丁 patch）
  → Manager 将 patch 合并进实时设备状态（只接受设备已声明能力）、写缓存、publish devices_changed(control)
  → SSE → 前端 refreshDevices(full) + refreshHouse() → 卡片遥测/功耗与 3D 侧栏控制值同步
```

外部途径（如直接调用 HA 或本机 API）改变设备状态后，下一次轮询 → `devices_changed(poll)` → SSE → 浏览器自动更新，无需手动刷新。

## 7. 3D 场景与拾取

- 数据：`/api/house` 返回 `{house}`；媒体基址 `files_base=/media/<house_id>/`，`scene/house.glb` 为外壳，每件物品的 `mesh` 为独立 GLB，按 `position` / `rotation_y` 摆放。
- 渲染：`WebGLRenderer(antialias, preserveDrawingBuffer)`、ACES Filmic 色调映射、半球光 + 带阴影主光 + 补光、地面与网格；`OrbitControls` 带阻尼，限制最大俯仰角。
- 视角：`fitView('iso')` 按包围盒自动取景成「无顶俯视 dollhouse」；`fitView('top')` 正俯视。
- 拾取：`pointerdown/up` 位移 < 6 px 视为点击 → `Raycaster` 命中 `userData.itemId`（物品组及其子网格）→ 选中框 `BoxHelper` + 右侧详情面板（元信息、绑定下拉、设备控制与遥测）。
- 标签：每个房间的 `.room-label` 每帧由 3D 锚点投影到屏幕坐标，可整体隐藏。
- 筛选：按房间、`仅显示已绑定`；筛选后 `visiblePickMeshes` 同步更新，保证不可见物品不可被拾取。
- 视角切换 tab 时若 `state.house` 变化或场景未构建（`sceneHouseId` 不一致）则 `buildScene()` 重建。

## 8. 存储布局与安全

```
<data_dir>/
├── config.json                 # { platforms: {<id>: {enabled, config}}, ai_providers: {...} }
├── current_house.json          # { house_id }
├── houses/house-YYYYMMDD-HHMMSS-xxxx/   # 解压后的 house_v1 内容（原包 zip 不落盘为可执行文件）
├── jobs/job-MMDD-HHMMSS-xxxx/  # job.json + inbox/ + frames/ + out/（house_v1.zip、preview.png）
├── samples/                    # 按需生成的示例 zip
├── uploads/                    # 走位视频等原始上传
└── powerlens/                  # 内嵌 PowerLens 本地状态（节点身份、电价/手动节点、TDP 覆盖等）
```

- 默认只监听 `127.0.0.1`；无登录鉴权，**不要直接暴露到公网**。
- `/static/*` 与 `/media/*` 做路径规范化并限制在前缀目录内，拒绝 `..`、反斜杠与非法 house id；`house.json` 等内部元数据不经 `/media` 暴露。
- 密钥字段（HA token、海尔 client_secret/access_token/refresh_token、MCP token）只写不读：接口回显清空并给 `secrets_set`；保存时若留空或传回 `••••••••` 占位符则保持旧值。
- 户型 zip 导入校验见 [`house-package-v1.md`](house-package-v1.md)；任务输出再次走同一套校验后才允许「导入全屋」。

## 9. 测试体系

- `tests/test_core.py`：模型校验、demo 聚合与零平台模式、能力/设备/平台错误、秘密配置掩码、持久化与重启、停用隔离。
- `tests/test_adapters_http.py`：假 HA 服务（17 实体→14 设备、各域映射、服务调用、401 提示、与 demo 共存重复提示）；假海尔 OAuth 服务（未配置/未授权、state 校验、token 回调、401 refresh 重试）；PowerLens（hosts 解析、快照映射、UDP 发现、不可达、集成总功耗）。
- `tests/test_twin3d.py`：GLB 构建与解析、坏 GLB、家具类别、示例包结构、各类恶意/非法 zip 拒绝、导入/绑定/解绑/复位与事件同步。
- `tests/test_ai.py`：Mock MCP 协议往返、`MCPClient` 能力、Provider 测试、JobManager 全管线（builtin / mock_mcp / custom_mcp / scan 自动外墙 / 非法扫描失败 / 重启恢复与中断标记 / ffmpeg 视频抽帧 / 无 vision_tool 拒绝 / 损坏视频）。
- `tests/test_server.py`：静态资源与路径穿越、meta/health/platforms、保存/测试/OAuth、零平台 API、设备控制成功与各类错误、house 导入/绑定/媒体、AI providers 与 jobs 全流程、视频上传、SSE hello。
- `tests/test_powerlens.py`：内嵌 PowerLens：PowerService 快照核心字段与保真度、`info` 的 embedded 标识、历史与间隔钳制、`cluster` 含本机、适配器内嵌本机节点与无服务降级、远端节点字段映射（`host.name` / `network` / `power.mode` 优先）、`/api/powerlens/*` 全路由、根路径兼容别名、SSE 帧、手动节点增删、启用适配器后 12→13 台设备并并入总功耗、`start_powerlens=False` 的 503 降级。
- `tests/test_android_bridge.py`：Android APK 启动桥 `homelens.android_bridge`（Chaquopy 调用入口）：`start(dataDir)` 启动进程内服务、返回端口幂等、首页与 `power.js/power.css/three` 静态资源、内嵌 PowerLens 可用与首帧快照。
- `tests/e2e_ui.py`：启动真实子进程服务 + Playwright headless Chromium（SwiftShader 软件 WebGL），58 项断言覆盖全部六个页签（含内嵌 PowerLens 实时连接、功耗数值、局域网设备表、内嵌版标识、总览卡片与跳转）、3D 拾取绑定控制、外部 API→SSE 刷新、零平台切换、视频与扫描任务，并输出 `docs/screenshots/*.png`。