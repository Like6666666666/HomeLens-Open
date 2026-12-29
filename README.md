# HomeLens · 全屋镜

> **1:1 全屋数字孪生 + 模块化智能家居控制**：把家里的户型、房间与每一件物品搬进 3D 场景，点击物品就能绑定并控制对应智能设备；平台适配器可「一个都不接 / 只接一个 / 多个同时接」，互不拖累。

- 版本：`0.5.7`（M0–M3 里程碑 + 内嵌 PowerLens + 3D 户型聚焦交互 / 360° 视角 + 手机功耗总耗电 + DeepSeek 大肥鱼 3D 角色 + 局域网功耗上传同步 + Android APK 内置 Pillow 修复启动失败 + 启动阶段诊断与启动加固 + 修复启动页转圈 + 手机端 UI 按钮点击修复）
- 运行时：Python ≥ 3.10 + `psutil ≥ 5.9`（仅内嵌 PowerLens 采集器使用，缺失时该模块自动降级为不可用，其它功能照常）+ `Pillow ≥ 10`（可选，仅 2D 户型预览图使用，懒加载；缺失或加载失败时退回纯 Python PNG 渲染）+ 浏览器（Three.js r170 已内置于 `web/static/vendor/three/`）
- 可选外部命令：`ffmpeg`（仅「走位视频」生成来源需要抽帧）

![总览](docs/screenshots/01-dashboard.png)

> **关于内置户型**：本开源版本仅内置「示例三居室（9m × 7m）」示例作品与演示数据，不包含任何个人住宅的布局、内饰或实拍资料；你可以通过「3D 生成 → 导入」导入自己的 `house_v1.zip` 私有户型，数据只保存在本机。

---

## 1. 当前进度（M0–M3）

| 里程碑 | 目标 | 状态 | 说明 |
| --- | --- | --- | --- |
| **M0 核心骨架** | 统一设备/能力模型、平台管理器、配置持久化、事件总线、Web 服务 | ✅ 完成 | `core/`：设备 ID `<platform>:<native_id>`、能力规格表、秘密字段掩码保存、故障隔离、SSE 推送 |
| **M1 平台适配器** | 模块化接入智能家居平台（可 0/1/多个），含米家、华为、格力、海尔等 | ✅ 完成（4 个内置适配器 + 扩展 SDK） | `demo`（12 台仿真设备）、`ha`（Home Assistant REST 桥接，可间接覆盖米家/格力/海尔/Matter）、`haier`（海尔智家开放平台 OAuth + 云 API）、`powerlens`（局域网功耗/性能节点，UDP 发现 + HTTP 快照）。**米家 / 华为 / 格力目前走 HA 桥接**，官方云直连适配器留作扩展点 |
| **M2 数字孪生 + 3D 生成** | `house_v1` 资产包、GLB 校验/渲染、物品↔设备绑定、3D 生成工作台 | ✅ 完成 | 内置示例三居室（5 房间 / 23 物品 / 63 ㎡），也支持导入任意 `house_v1.zip` 自定义户型；内存/磁盘双重 zip 校验、Three.js 俯视 3D、点击拾取、房间筛选、物品绑定与设备控制、平面预览图、`.zip` 导出 |
| **M3 扫描 / 视频 → 3D MCP 管线** | 3D 扫描 JSON / 走位视频 → MCP 客户端 → 3D 户型包 → 导入全屋 | ✅ 管线完成（含模拟识别器） | 完整的 MCP Streamable HTTP 客户端、任务队列与进度日志、ffmpeg 抽帧、内置 Mock 3D MCP Server、`custom_mcp` 自定义服务；**真实 LiDAR 设备直连、真实视频理解模型、3DGS 渲染仍是后续扩展点**（见 §10） |
| **M3+ 内嵌 PowerLens** | 把原独立版 PowerLens（跨平台实时功耗 + 整机性能 + 局域网聚合）并入 HomeLens 原生模块 | ✅ 完成（v0.3.0） | 「功耗 / 性能」页签（实时功耗、CPU/内存/磁盘/网络/GPU/温度/进程、局域网节点与总功耗趋势、采样间隔/手动节点/IP 段扫描）、总览「电脑功耗与性能」卡片、`/api/powerlens/*` 接口与 SSE；本机可作为节点被独立 PowerLens 及同网 HomeLens 发现（UDP 48770），也可在接入中心启用 `powerlens` 适配器并入全屋设备与总功耗  |
| **v0.4.0 3D 聚焦交互 + 360° 视角** | 在 3D 全屋 / 设备 / 功耗页实现「设备 → 房间 → 设备 3D 模型」两级聚焦、右侧详情（开关 / 功耗 / 性能）、360° 自由拖拽视角；APK 首次启动自动导入随包附带的示例三居室 | ✅ 完成（v0.4.0） | 详见 `android/README.md` |
| **v0.5.1 手机功耗 + 大肥鱼** | 「手机功耗总耗电」汇总 Android / HarmonyOS / iOS 手机节点总功率、今日耗电与电费、电量 / 充电 / 亮屏状态（总览 + 功耗页 + LAN 表电池列 + 手机设备详情）；3D 全屋内置 DeepSeek 大肥鱼：扫地机器人开启→旁扫地、玩手机→沙发刷手机、Steam 游戏→电脑桌打游戏、23:00–06:00→夜深提示、鸿蒙手表睡眠信号→穿睡衣盖被子睡觉 💤 | ✅ 完成（v0.5.1） | 详见 `android/README.md` |
| **v0.5.2 大肥鱼 3D 角色** | 内置大肥鱼角色：正 / 侧 / 背三视图立绘组成三向对齐立牌式 3D 角色，睡衣睡眠用同角色睡衣立绘 + 3D 蓬松被子 / 枕头 / Zzz，保留 6 场景与 3D 道具 | ✅ 完成（v0.5.2） | 详见 `android/README.md` |
| **v0.5.3 局域网功耗上传同步** | 同一局域网内检测并上传功耗数据到另一台 HomeLens：本机功耗 / 手机电量 / 亮屏 / 今日耗电快照 POST 到接收端，接收端并入局域网设备表、全域总功耗与手机功耗总耗电，并驱动大肥鱼状态（如手机亮屏 → 玩手机） | ✅ 完成（v0.5.3） | 详见下文「5.2 局域网功耗上传同步」与 §9 测试结果 |

> 所有「演示/模拟」结果在 UI 与生成日志中都会明确标注（如「演示识别器」「演示 · 示例布局」），不会被当作真实识别结果。

---

## 2. 快速开始

```bash
cd homelens
# 方式一：直接运行（推荐开发期）
PYTHONPATH=. python3 -m homelens serve --port 8765 --data data
# 方式二：安装后运行
pip install -e . && homelens serve --port 8765 --data data
```

打开 <http://127.0.0.1:8765>。首次启动默认启用「内置仿真家居」（12 台虚拟设备，全屋 2021 W），并自动在 `127.0.0.1:8766` 拉起本地 Mock 3D MCP（可用 `--no-mock` 关闭）；同时自动启用内嵌 PowerLens，实时采集本机功耗与性能并监听 UDP 48770 做局域网节点发现（可用 `--no-powerlens` 整体关闭，或 `--no-powerlens-lan` 仅关闭局域网发现；环境变量 `HOMELENS_POWERLENS_LAN=0`、`HOMELENS_POWERLENS_UDP=<port>` 等同效）。

其它命令：

```bash
python -m homelens sample-zip house_v1_sample.zip   # 导出一份示例 house_v1 资产包
python -m homelens scan-example scan.json           # 导出一份扫描 JSON 示例（模拟 RoomPlan 导出）
python -m homelens mock-mcp --port 8766             # 单独启动 Mock 3D MCP Server
```

### Android APK（v0.5.7）

已封装可独立运行的 Android APK（Chaquopy 内嵌 Python 3.12 + psutil / Pillow Android wheel + 全屏 WebView 加载进程内 HomeLens 服务，含内嵌 PowerLens，无需电脑端在线）：

- 产物：项目根目录 `HomeLens-v0.5.7.apk` 或 `homelens/dist/HomeLens-v0.5.7.apk`（`arm64-v8a` / `x86_64`，Android 7.0+，debug 签名自用侧载）
- 内置示例三居室：APK 内 `homelens/assets/sample_house.zip` 会在首次安装 / 从 0.3.x 升级后自动导入一次（5 空间 / 23 物品 / 63㎡），打开即在「3D 全屋」看到示例户型；之后自己导入或生成的户型不会被覆盖
- v0.5.1 新增：Android 本机电池/亮屏采集（`filesDir/data/android_env.json`，`HOMELENS_ANDROID_ENV` 注入 PowerLens）、手机功耗汇总、3D 大肥鱼 6 场景（`GET /api/fish/state`、`POST /api/fish/scenario`、`POST /api/fish/signal`）；可设 `HOMELENS_DEMO_PHONE=1` 在电脑上预览演示手机
- v0.5.2 更新：DeepSeek 大肥鱼改为三视图立牌式 3D 角色（`web/static/bigfish/*.png` 三向立牌 + 睡衣立绘 + 3D 被子 / 枕头 / 道具），并清理发丝 / 腿间 / 鲸尾处白色背景空洞
- v0.5.3 更新：功耗页新增「局域网功耗上传同步」卡片，可检测同网段 HomeLens 接收端（或手动填 `IP:端口`）并把本机功耗 / 手机状态上传到接收端；软件端合并到设备表、总功耗与手机总耗电并联动大肥鱼。**APK 可作为上传端同步到电脑端**（电脑端需 `--host 0.0.0.0`）；APK 自身仍只监听 `127.0.0.1`，不能作为接收端被其它设备上传
- v0.5.7 UI 修复（部分按钮点不动）：① 手机端顶部导航改为「品牌 + 3×2 网格」，6 个页签全部在屏幕内可见可点（此前「功耗 / 性能」「接入中心」「3D 生成」横向溢出到 390px 屏幕外）；② 触摸期间暂停会整块重绘 innerHTML 的定时刷新（2s 电脑卡片 / 5s 总览轮询），避免手指未抬起按钮 DOM 就被替换导致点击丢失；③ 总览「电脑功耗与性能」卡片的「📍 3D 定位」按钮移到静态卡片头部，不再每 2 秒随内容重建；④ 全局补充 `touch-action: manipulation` 与点击高亮，减少 WebView 触控延迟。
- v0.5.6 修复（打开后一直转圈）：`MainActivity.onPageFinished()` 之前只隐藏了 `statusView` 文字，没有隐藏它的父容器 `splash`，导致启动页背景与 `ProgressBar` 转圈一直盖在已加载的网页上。现改为页面加载完成后隐藏整个 `splash` 容器与进度条再显示 WebView；同时 `android_bridge.start(..., defer_powerlens=True)` 由 MainActivity 显式传入，确保 Android 一定走延迟 PowerLens 路径。**桌面端零改动**：`server.py` 的 `server_bind` 仅当 `HOMELENS_ANDROID_BRIDGE=1`（仅 Android 启动桥设置）时跳过 `getfqdn`，桌面端仍走标准库原实现；`twin3d/preview.py` 仅 Android 懒加载 Pillow，桌面端保持导入时加载 Pillow 的原逻辑；未重新打包或更改 `.exe` / `.dmg`。
- v0.5.5 启动加固（v0.5.4 安装后仍闪退 / 卡在「正在启动本地服务…」）：① Pillow 改为彻底懒加载——模块导入与启动完全不触碰 PIL，只在真正渲染 2D 户型预览时才导入，失败自动退回纯 Python PNG 渲染；② HTTP 服务绑定跳过 `socket.getfqdn()` 反向 DNS，避免 Android 无网 / DNS 异常时卡住；③ Android 上内嵌 PowerLens（psutil / 网卡枚举 / UDP 监听）改为端口就绪后在后台线程启用，不再阻塞首屏；④ 启动页实时显示当前阶段与版本号（初始化 Python 运行时 → 加载启动桥 → 启动本地服务 → 服务已就绪），阶段同时写入 `filesDir/data/boot_stage.txt`，若仍失败请把启动页文字或报错截图反馈
- v0.5.4 修复：APK 启动报 `ModuleNotFoundError: No module named 'PIL'`——`twin3d/preview.py` 导入 Pillow 但旧 APK 未打包（与机型 / 系统无关，所有 Android 设备都会失败）。现已在 Chaquopy pip 中加入 `pillow==11.0.0`（arm64-v8a / x86_64），并让 `preview.py` 在 Pillow 缺失时降级为纯 Python PNG 渲染
- 重新构建：`cd android && ANDROID_HOME=<sdk> JAVA_HOME=<jdk17> ./build_apk.sh`；细节与限制见 [`android/README.md`](android/README.md)

数据目录（`--data`，默认 `./data` 或环境变量 `HOMELENS_DATA`）：`config.json`（平台与 AI 服务配置）、`houses/<house-id>/`（户型包）、`jobs/job-*/`（生成任务与产物）、`samples/`、`uploads/`、`powerlens/`（内嵌 PowerLens 节点身份与电价/手动节点等本地配置）。真实密钥只保存在本机数据目录，接口回显会清空并仅返回 `secrets_set` 标记。

---

## 3. 界面导览

| 页签 | 作用 |
| --- | --- |
| **总览** | 在线设备数、已接入平台数、全屋实时功耗、数字孪生统计；房间与物品一览；平台连接状态；全屋功耗构成条 |
| **3D 全屋** | Three.js 俯视 3D 户型（房间标签 / 45° 视角 / 俯视 / 重置 / 仅显示已绑定）；点击物品查看详情 → 绑定设备 → 直接控制开关/亮度/温度/风速等；房间筛选 |
| **设备** | 跨平台统一设备卡片：搜索、平台筛选、类别筛选；每张卡片直接控制并实时显示遥测（功率、电量、温度、湿度…） |
| **功耗 / 性能** | **内嵌 PowerLens**：本机实时整机功耗（实测 / 半实测 / 模型估算及分项构成、今日用电量与电费）、CPU / 内存 / 磁盘 / 网络 / GPU / 温度 / 进程排行、局域网设备表与全域总功耗趋势、采样间隔切换、手动添加节点与 IP 段扫描（SSE 实时推送） |
| **接入中心** | 平台适配器卡片（保存配置 / 测试连接 / 启停 / OAuth 授权）＋ 3D AI 服务卡片（`builtin` / `mock_mcp` / `custom_mcp` 配置与测试） |
| **3D 生成** | 三种来源：**示例户型（一键）**、**3D 扫描 JSON**、**走位视频录制**；选择 3D 生成服务 → 实时进度与日志 → 预览图与统计 → 「导入到全屋 3D」或下载 `house_v1.zip`；下方可直接校验并导入其它 AI 工具生成的 zip |

| 3D 全屋 · 物品绑定与控制 | 3D 生成 · 走位视频 |
| --- | --- |
| ![3D 全屋](docs/screenshots/04-twin-item-control.png) | ![走位视频](docs/screenshots/07-studio-video.png) |

![功耗 / 性能（内嵌 PowerLens）](docs/screenshots/08-power.png)

发射端「局域网功耗上传同步」卡片与接收端「已接收的上传设备」（v0.5.3）：

![局域网功耗上传同步](docs/screenshots/10-sync-received.png)

更多截图见 `docs/screenshots/`：总览、生成结果、3D 全景、设备页、接入中心。

---

## 4. 项目结构

```
homelens/
├── homelens/
│   ├── __init__.py            # 版本与 APP_NAME
│   ├── __main__.py / cli.py   # python -m homelens serve|sample-zip|scan-example|mock-mcp
│   ├── server.py              # ThreadingHTTPServer：静态资源、REST API、SSE、错误映射
│   ├── core/
│   │   ├── models.py          # Device/Capability/PlatformStatus 与能力规格表
│   │   ├── manager.py         # HomeCore：适配器注册、启停、轮询、控制、故障隔离
│   │   ├── store.py           # 原子写 JSON 持久化、目录约定
│   │   └── bus.py             # 线程安全发布/订阅事件总线
│   ├── adapters/
│   │   ├── base.py            # PlatformAdapter SDK（meta/config_fields/poll/execute/OAuth 钩子）
│   │   ├── registry.py        # 内置适配器注册表
│   │   ├── demo.py            # 内置仿真家居（12 设备）
│   │   ├── ha.py              # Home Assistant REST 桥接
│   │   ├── haier.py           # 海尔智家开放平台（OAuth2 + 云 API）
│   │   ├── powerlens.py       # PowerLens 局域网节点（UDP 发现 + HTTP 快照）
│   │   └── _http.py           # 纯标准库 HTTP 客户端与异常类型
│   ├── powerlens/             # 内嵌 PowerLens（原独立版 powerlens 采集内核 + service.py 常驻服务）
│   │   ├── service.py         # PowerService：状态目录、Collector + LanManager、snapshot/history/info/cluster/scan/peers
│   │   ├── collector.py       # 采样线程、环形历史、SSE 订阅队列
│   │   ├── lan.py             # UDP 48770 信标发现 + 主动拉取 /api/snapshot 聚合多节点 + 接收上传设备
│   │   ├── sync.py            # v0.5.3 局域网功耗上传同步（目标管理 / 检测 / 立即与自动上传）
│   │   ├── platforms.py       # 平台识别、能力与保真度说明
│   │   ├── power/             # manager / estimator / battery / rapl（实测→半实测→模型估算）
│   │   ├── providers/         # cpu / memory / disk / network / gpu / thermal / processes 采集器
│   │   └── config.py          # 常量、电价、状态目录（set_state_dir 由 PowerService 指定）
│   ├── twin3d/
│   │   ├── schema.py          # house_v1 数据校验与常量（白名单、大小限制）
│   │   ├── glb.py             # 纯 Python GLB 检查 / 生成辅助
│   │   ├── furniture.py       # 程序化 L2 家具/家电 GLB 建模器
│   │   ├── shell.py           # 户型外墙/内墙/地板/门窗 GLB 生成
│   │   ├── preview.py         # 纯 Python 平面预览 PNG 渲染
│   │   ├── sample.py          # 示例三居室数据与扫描 JSON 示例
│   │   └── package.py         # HouseManager：zip 导入校验、导出、绑定/解绑、复位
│   ├── ai/
│   │   ├── mcp_client.py      # MCP Streamable HTTP + JSON-RPC 2.0 客户端
│   │   ├── mock_mcp_server.py # 本地 Mock 3D MCP Server（工具协议参考实现）
│   │   ├── providers.py       # 3D AI 服务配置（builtin/mock_mcp/custom_mcp）与测试
│   │   └── pipeline.py        # JobManager：生成任务队列、抽帧、MCP 调用、打包、持久化恢复
│   └── web/
│       ├── index.html         # 单页应用骨架（六个页签，含 #page-power 内嵌面板）
│       ├── style.css          # 深色玻璃拟态主题 + 总览「电脑功耗与性能」卡片
│       └── static/
│           ├── app.js         # 前端逻辑（ES Module）：SSE、设备控制、3D 场景、生成工作台、功耗页签调度
│           ├── power.js       # 内嵌 PowerLens 前端（API 切到 /api/powerlens，暴露 HomeLensPower.refresh）
│           └── power.css      # 原 PowerLens 样式，全部作用域限定在 #page-power 下
├── android/                   # Android APK 工程（Chaquopy + WebView；gradlew / build_apk.sh / README）
├── docs/                      # 架构、户型包规范、MCP 对接文档与截图
├── tests/                     # 8 个 unittest 模块（77 用例）+ Playwright E2E（59 项检查）
├── pyproject.toml
└── README.md
```

更详细的模块职责、事件、错误码与「如何新增一个平台适配器（以格力/米家/HomeKit 为例）」见 [`docs/architecture.md`](docs/architecture.md)。

---

## 5. 模块化平台接入

每个平台都是一个独立 `PlatformAdapter`，在「接入中心」独立配置、独立启停、独立轮询；某个平台报错只影响它自己的状态，不会拖垮其它平台与 3D 全屋。

| 适配器 ID | 名称 | 传输方式 | 说明 | 配置字段 |
| --- | --- | --- | --- | --- |
| `demo` | 内置仿真家居 | 虚拟仿真 | 12 台虚拟设备（灯 / 空调 / 窗帘 / 插座 / 门锁 / 传感器 / 扫地机…），零配置，可随时停用（停用即回到零平台状态） | — |
| `ha` | Home Assistant 桥接 | 桥接（HA / MQTT） | 通过 HA REST API 接入；HA 背后的米家（官方集成）、格力、海尔、Matter 等实体统一映射为 HomeLens 设备。仅使用 HA 公开 REST API，不内嵌米家私有协议 | `base_url`、`token`（长期访问令牌）、`include_domains`、`exclude_entities` |
| `haier` | 海尔智家开放平台（海极网） | 官方云 API | OAuth2 授权码流程（`authorize_url` → 回调保存 token → 401 自动 refresh 重试），云端设备/属性映射与控制 | `client_id`、`client_secret`、`auth_url`、`token_url`、`api_base`、`devices_path`、`control_path`、`scope`、`redirect_uri`、`access_token`、`refresh_token` |
| `powerlens` | PowerLens 功耗 / 性能节点 | 局域网本地 | 连接局域网内的 PowerLens 节点（UDP 广播发现或手工填 `hosts`），把整机功耗作为 `power_w` 遥测并入全屋总功耗（只读）。**v0.3.0 起：启用该适配器会自动把本机内嵌 PowerLens 作为「本机电脑 · <节点名>」0 号节点并入**（即使没填任何 `hosts` 也有 1 台设备；可再用 `hosts`/`discover` 叠加其它电脑、手机节点） | `hosts`、`discover`、`udp_port`、`discover_timeout` |

**三种组合方式**都支持并有自动化测试覆盖：
- **零平台**：停用全部平台 → 全屋总功耗 0 W、设备列表为空；3D 户型、物品与本地 PowerLens 仍可正常使用；重新启用即刻恢复。
- **单平台**：只启用 `ha` 或 `haier` 或 `powerlens`。
- **多平台并存**：例如 `demo` + `ha` 同时启用，设备合并展示，同名/同房间设备会提示「重复设备」徽章。

统一能力模型（`core/models.py`）：控制类 `on_off`、`brightness`(0–100)、`color_temp`(2000–6500 K)、`target_temp`(5–35 ℃)、`hvac_mode`、`fan_speed`、`swing`、`position`、`volume`、`lock`、`mode`；只读遥测 `power_w`、`energy_kwh`、`temperature`、`humidity`、`pm25`、`battery`。

### 5.1 内嵌 PowerLens（电脑功耗与性能）

原独立版 PowerLens 已作为原生包 `homelens/powerlens/` 并入：在 HomeLens 进程内常驻一个 `PowerService`（`Collector` 采样线程 + `LanManager` UDP 发现/Aggregator），不额外占端口、不需要另装程序。

- **采集**：`psutil` 读取 CPU / 内存 / 磁盘 / 网络 / 进程，`power/` 按「电池或 RAPL 实测 → 混合 → TDP/使用率模型估算」给出 `power.total_w` 与分项 `breakdown`、今日 Wh 与电费；不可用的传感器（如容器/虚拟机里的 GPU、温度、电池）会明确显示 `—` 而不是伪造数值。采样间隔 0.5–10 s 可调。
- **局域网聚合**：节点以 UDP 48770 广播信标并可被同网节点拉取 `/api/snapshot`（兼容根路径别名），HomeLens 同时把自己的 `/api/info`（`app: "PowerLens"`）与 `/api/snapshot` 暴露出去，所以**独立运行的旧版 PowerLens、另一台 HomeLens 都能互相发现并合并总功耗**。也可在页面里手工添加 `ip:port` 节点或按 CIDR 扫描。
- **页面**：「功耗 / 性能」页签是完整 PowerLens 面板（全部卡片、图表、控制），样式作用域隔离在 `#page-power` 下；总览右列新增「电脑功耗与性能」卡片每 2 s 刷新并给出「查看详情」跳转入口。
- **与全屋打通**：默认不改变全屋设备统计；当用户在「接入中心」启用 `powerlens` 适配器时，本机节点立刻成为 `platform=powerlens`、`category=computer` 的只读设备，`power_w` 并入全屋实时功耗与功耗构成条。
- **降级**：未装 `psutil` 或使用 `--no-powerlens` 时，页签与卡片显示「内置 PowerLens 不可用/未启用」，`/api/powerlens/*` 返回 503 与中文提示，其余全部功能不受影响。

### 5.2 局域网功耗上传同步（v0.5.3）

与上面的「UDP 发现 + 主动拉取」互补：有些设备（例如只监听 `127.0.0.1` 的 Android APK，或被防火墙挡住入站连接的电脑）不能被其它机器拉取，但**它们可以主动把功耗上传给局域网里的 HomeLens**。

**工作方式**

- 上传端：在「功耗 / 性能」页底部的「🔁 局域网功耗上传同步」卡片里，点「检测局域网」自动扫描同网段 `HomeLens` 接收端，或手动填 `IP:端口`（默认端口 `8765`）→ 点「立即上传」；开启「自动上传」后会按设定间隔（1–300 秒，默认 5 秒）持续推送，目标最多 16 个。
- 接收端：必须监听局域网地址，电脑端用下面命令启动：

  ```bash
  PYTHONPATH=. python3 -m homelens serve --host 0.0.0.0 --port 8765
  ```

  上传端页面「本机接收地址」显示 `局域网可接收` 才表示自己能被别人上传；显示 `仅本机可访问` 时（包括 Android APK 内置服务），只能作为上传端。
- 接收端收到后：把上传端作为「已接收的上传设备」并入局域网设备表与全域总功耗，并按有效期（默认 30 秒，自动按上传间隔 ×3 调整，范围 5–3600 秒）判定在线；若上传的是手机节点，还会并入「手机功耗总耗电」卡片（功率、电量、充电、亮屏、今日耗电）并触发 DeepSeek 大肥鱼对应状态（亮屏 → 玩手机等）。
- 持久化：目标列表与自动上传配置保存在 `<data>/powerlens/sync.json`；接收端最近收到的设备保存在 `<data>/powerlens/sync_received.json`，服务重启后仍可见（过期后显示离线）。

**接口**

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/powerlens/sync` | 当前同步配置、本机接收地址与是否可被局域网接收、上次上传结果、已接收统计 |
| POST | `/api/powerlens/sync/discover` | 扫描同网段可接收上传的 HomeLens（可传 `cidr`，如 `192.168.1.0/24`），返回候选列表 |
| POST/DELETE | `/api/powerlens/sync/targets` | 添加 / 删除上传目标（`address`: `IP` 或 `IP:端口`） |
| POST | `/api/powerlens/sync/config` | 设置 `auto`（是否自动上传）与 `interval`（秒） |
| POST | `/api/powerlens/sync/push` | 立即向全部目标上传一次当前功耗快照，返回逐目标成功 / 失败与错误信息 |
| POST | `/api/powerlens/sync/upload` | **接收端入口**：接收 `schema: "homelens.power.sync.v1"` 的上传载荷（含整机快照、可选手机快照），校验后入库并返回接收结果 |

**限制与注意**

- 上传协议面向**可信局域网**，没有账号 / 令牌校验，请勿把端口映射到公网；对外暴露前需自行加反向代理鉴权。
- 上传端与接收端需要在同一广播域 / 可路由的局域网；跨 VLAN 或开启 AP 隔离时自动发现可能找不到，请手动填写接收端 `IP:端口`。
- Android APK 内置 HTTP 服务仅监听 `127.0.0.1`，因此「手机 APK → 电脑端 HomeLens」可用，「电脑 → 手机 APK」不可用（页面会明确提示）。

---

## 6. 户型资产包 `house_v1`

一个 `house_v1.zip` 就是一份自包含的户型资产：

```
manifest.json           # schema_version=house_v1、名称、单位、来源、生成器信息
floorplan.json          # rooms（多边形 + 高度）、walls（起止点 + 厚度 + 门窗洞口）
objects/objects.json    # 物品清单：id、room_id、category、label、position、size、rotation_y、mesh
objects/*.glb           # 每件物品的 GLB 模型
scene/house.glb         # 墙体/地板/门窗等户型外壳整体模型
preview.png             # 顶视预览图（PNG）
```

导入时会做完整性与安全校验（zip 条目数、解压大小、路径穿越、重复条目、后缀白名单、GLB 头检查、PNG 头检查、schema 校验、mesh 引用存在性），失败返回 400 与逐条 `details`。详见 [`docs/house-package-v1.md`](docs/house-package-v1.md)。

---

## 7. 3D 扫描 / 走位视频 → 3D AI 模型 MCP → 导入显示

```
扫描 JSON / 走位视频 ──► JobManager（抽帧、识别、逐物品生成、打包、校验）
                              │  MCP Streamable HTTP（JSON-RPC 2.0）
                              ▼
             builtin / mock_mcp / custom_mcp（任意真实 3D AI MCP）
                              │
                              ▼
                 house_v1.zip ──► 导入到 3D 全屋（物品可绑定设备并控制）
```

| 3D AI 服务 | 状态 | 说明 |
| --- | --- | --- |
| `builtin` 内置程序化 3D 生成器 | 默认启用 | 纯本地、零依赖：按平面图生成墙体地板门窗 + 程序化 L2 家具模型；走位视频用 ffmpeg 抽帧后由「演示识别器」返回示例布局（明确标注 demo） |
| `mock_mcp` 本地 Mock 3D MCP | 默认启用 | `http://127.0.0.1:8766/mcp`，完整走真实 MCP 协议：`initialize` → `tools/list` → `tools/call`，工具 `generate_object` / `analyze_walkthrough` |
| `custom_mcp` 自定义 3D AI MCP | 默认禁用 | 在「接入中心 → 3D AI 服务」填入任意真实 3D 生成 MCP（如 Hunyuan3D / Tripo / Meshy / Blender MCP 等）的 endpoint、token、工具名与视频理解工具名 |

工具契约、错误处理、任务状态机与真实 MCP 对接步骤见 [`docs/mcp-3d.md`](docs/mcp-3d.md)。

---

## 8. HTTP API 摘要

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` `/api/meta` | 健康检查 / 能力规格与类别字典 |
| GET | `/api/platforms` `/api/platforms/<id>` | 平台列表与详情（配置回显去除密钥） |
| POST | `/api/platforms/<id>` `/api/platforms/<id>/test` | 保存配置（可启停）/ 测试连接 |
| GET | `/api/platforms/<id>/authorize_url` → `/api/oauth/<id>/callback` | OAuth 授权入口与回调 |
| GET | `/api/devices` | 设备列表、摘要、重复设备提示 |
| POST | `/api/devices/<url-encoded id>/control` | 控制设备（如 `{"on_off": true, "brightness": 60}`） |
| GET | `/api/house` | 当前户型（房间含 `device_ids`、物品含解析后的设备对象、绑定关系） |
| POST | `/api/house/import` | 导入 zip（`application/json` 传 `{"job_id"}` 或 raw zip） |
| POST | `/api/house/reset` | 复位到示例户型 |
| GET | `/api/house/sample.zip` `/api/house/scan-example.json` | 下载示例包 / 扫描 JSON |
| POST | `/api/house/items/<item_id>/bind` `/unbind` | 物品绑定 / 解绑设备 |
| GET/POST | `/api/ai/providers` `/api/ai/providers/<id>` `/test` | 3D AI 服务配置与连接测试 |
| GET/POST | `/api/ai/jobs` `/api/ai/jobs/upload?kind=video` `/api/ai/jobs/<id>` `/preview` `/package` `/import` | 创建任务、上传视频、查询、预览、下载 zip、导入 |
| GET | `/api/events` | SSE：`hello`，随后推送 `devices_changed` / `platforms_changed` / `house_changed` / `providers_changed` / `job_updated` |
| GET | `/api/powerlens/snapshot`（兼容 `/api/snapshot`） `/history?limit=` `/info`（兼容 `/api/info`） `/cluster` | 本机完整快照 / 历史点 / 能力与节点信息（`embedded: true`）/ 局域网聚合（本机 + 发现与手动节点、摘要、历史）；旧版 PowerLens 可直接读取 `/api/info`、`/api/snapshot` |
| GET | `/api/powerlens/stream` | SSE：每个采样周期推送一条完整 snapshot（`data: {...}`） |
| GET/POST/DELETE | `/api/powerlens/sync` `/sync/discover` `/sync/targets` `/sync/config` `/sync/push` `/sync/upload` | 局域网功耗上传同步（v0.5.3）：查看配置与接收地址 / 扫描同网段接收端 / 增删目标 / 自动上传设置 / 立即上传 / 接收端入库，详见 §5.2 |
| GET/POST | `/api/fish/state` `/api/fish/scenario` `/api/fish/signal` | 大肥鱼状态查询 / 切换场景（auto、sweeping、phone、steam、sleep_tip、watch_sleep）/ 接收鸿蒙手表睡眠信号（`sleeping`、`source`、`ts`、`since`） |
| POST | `/api/powerlens/interval` `/peers` `/scan` | 设置采样间隔（0.5–10 s）/ 添加手动节点（`host:port` 或 `address`）/ 按 CIDR 扫描节点 |
| DELETE | `/api/powerlens/peers` | 删除手动节点（`key` 或 `host`+`port`） |
| GET | `/media/<house_id>/...` | 户型包内资源（`house.json` 与路径穿越一律拒绝） |

错误统一返回 `{"ok": false, "error": "...", "details"?: [...]}`；状态码映射：400 参数/校验、404 对象不存在、502 上游（适配器 / MCP / HTTP）失败、500 内部错误。

---

## 9. 测试与验收

```bash
# 1) 单元与集成测试（101 用例，含 test_fish_phone.py 14 项、test_lan_sync.py 7 项局域网同步端到端用例）
PYTHONPATH=. python3 -m pytest -q

# 2) 浏览器端到端验收（Playwright + headless Chromium）
python3 tests/e2e_ui.py          # 主界面 59 项检查
python3 tests/e2e_sync_ui.py     # 局域网功耗上传同步 31 项检查（两个真实 HomeLens 服务互传）
```

**v0.5.3 局域网同步实测结果**（`tests/e2e_sync_ui.py`，31/31 通过）：接收端 `--host 0.0.0.0`、上传端 `127.0.0.1` 两个真实服务；
上传端页面点「检测局域网」发现接收端 → 「添加并上传」成功 → 接收端 `/api/cluster` 出现 `pushed` 设备并入总功耗（本机 + 上传端 ≈ 96 W）且落盘 `sync_received.json` → 接收端页面显示已接收设备与「局域网可接收」→ 开启自动上传后接收次数持续增长 → 上传手机快照（4.8 W / 71% / 亮屏）后接收端手机汇总计入 4.8 W、总览手机总耗电卡片显示上传手机数据、大肥鱼自动切到玩手机状态 → 全程浏览器无 JS 错误。浏览器验收截图：`docs/screenshots/09-sync-before.png`、`10-sync-received.png`、`11-sync-phone.png`。

测试覆盖：核心模型与零平台模式、秘密配置掩码、HA 实体映射（假 HA 服务）、海尔 OAuth 全流程（假 OAuth 服务，含 401 refresh 重试）、PowerLens UDP 发现与快照、**Android 启动桥（`tests/test_android_bridge.py`：`homelens.android_bridge.start` 进程内服务、首页/静态资源、内嵌 PowerLens 可用、重复调用幂等）**、内嵌 PowerLens（`tests/test_powerlens.py`：PowerService 快照/历史/间隔/聚合、内嵌节点映射与降级、`/api/powerlens/*` 全路由与 SSE、旧版别名、`--no-powerlens` 降级、启用适配器后 12→13 台设备并并入总功耗）**、**大肥鱼手机联动与状态机（`tests/test_fish_phone.py`）**、**局域网功耗上传同步（`tests/test_lan_sync.py`：本机接收地址 / 检测候选 / 添加目标并推送后接收端总功耗聚合 / 坏载荷与自身上传拒绝 / 手机快照上传进入手机汇总并驱动大肥鱼 / 自动上传 / 无效目标报错）**、**GLB/示例包/恶意 zip 拒绝、Mock MCP 协议与 AI 管线（demo / mock_mcp / custom_mcp / 视频抽帧 / 损坏视频）、HTTP 路由与错误码、SSE、重启后任务恢复；E2E 在真实浏览器内完成「生成 → 导入 3D → 点击拾取物品 → 绑定 → 控制 → 外部 API 改状态 → SSE 自动刷新 → 视频/扫描生成 → 总览功耗卡 → 功耗 / 性能页签实时数据与局域网设备表 → 卡片跳转」完整闭环，以及 `e2e_sync_ui.py` 的双服务上传同步闭环，并校验零 console error。

---

## 10. 已知限制与后续路线

| 项 | 现状 | 计划 |
| --- | --- | --- |
| 米家 / 华为 / 格力官方云直连 | 目前通过 **Home Assistant 桥接**接入（米家官方 HA 集成、格力 `gree` 集成等）；未内置厂商私有协议 | M4 起按厂商开放平台文档实现独立适配器（复用 `PlatformAdapter` SDK，不改核心） |
| 真实 LiDAR 扫描导入 | 仅支持简化 `homelens_scan_v1` JSON（示例模拟 RoomPlan 导出） | 增加 RoomPlan USDZ / ARKit 网格 / 照片建模结果的转换器 |
| 走位视频真实识别 | 当前为「演示识别器」（返回示例三居室布局并明示）；真实视频理解需在 `custom_mcp` 配 `vision_tool` | 对接真实多模态 MCP 或本地视觉模型 |
| 3DGS 高斯泼溅渲染 | 资产包后缀白名单已放行 `.spz` / `.ply`，前端暂不渲染 | 接入 Three.js 3DGS 渲染器 |
| L3 照片级 1:1 模型 | 现为程序化 L2 示意比例模型（导入后可手动微调尺寸/位置，或替换为真实 3D 扫描 GLB） | 真实 3D AI MCP 生成 + 手工精细校准 |
| 多平台安装包 | **Android `.apk` 已完成**（v0.5.7：Chaquopy 内嵌 Python 3.12 + psutil/Pillow + 内嵌 PowerLens + 首次自动导入示例三居室 + 手机电池/亮屏采集 + 大肥鱼 3D 三视图角色 + 局域网功耗上传同步，WebView 加载本机 `127.0.0.1` 服务；debug 签名，尚未真机验证）；`.exe` / `.dmg` 仍待封装（当前构建机为 Linux 容器，无 Windows/macOS 打包环境）；鸿蒙版后续制作 | 后续：真机回归 + release 签名 + 前台服务保活 + 内置 ffmpeg 抽帧 + 鸿蒙手表睡眠信号接入；在 Windows / macOS 机器上 PyInstaller/Briefcase 封装 `.exe` / `.dmg`；GitHub Actions 自动构建 |
| 局域网上传同步 | v0.5.3 支持「上传端 → 接收端」推送；接收端需 `--host 0.0.0.0`；APK 仅可上传，不可作为接收端；无可信网络鉴权 | 后续：可选共享令牌、mDNS 发现、APK 前台服务局域网接收模式 |
| 鉴权与多用户 | 仅面向本机/可信局域网，默认监听 `127.0.0.1`，无登录 | 对外开放前需加访问令牌与 HTTPS |
| 功耗 | **本机由内嵌 PowerLens 直接采集**（电池/RAPL 可用则实测，否则 TDP 模型估算并明示 fidelity；虚拟机/容器无温度与 GPU 时显示 `—`）；其它设备功耗来自各平台遥测 + 局域网聚合的 PowerLens / HomeLens 节点。Android / iOS 端原生传感器采集随移动封装一起做 | 移动端原生功耗桥接；接入更多厂商开放平台后把空调/冰箱等大功率遥测也并入总功耗 |

---

## 11. License

MIT + No Capture License（MITNC-1.1，`LicenseRef-MITNC-1.1`，见仓库根目录 [`LICENSE`](LICENSE)）；随仓库附带的前端 Three.js 为 MIT，见 `homelens/web/static/vendor/three/LICENSE`。