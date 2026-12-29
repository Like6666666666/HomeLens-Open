# 3D AI 模型 MCP 对接说明

HomeLens 把「3D 扫描 / 走位视频 → 3D 户型包」做成了一条可插拔的管线：管线本身只依赖 **MCP（Model Context Protocol）** 这一个标准协议，任何暴露 MCP（Streamable HTTP）的 3D AI 工具都可以填 endpoint 接进来；不想接外部服务时，内置的 `builtin` 程序化生成器离线也能跑通全流程。

- 出站方向：HomeLens 是 **MCP Client**，去调用你在「接入中心 → 3D AI 服务」里配置的 MCP Server（本地或云端均可）。
- 入站方向：本仓库还附带一个 **Mock 3D MCP Server**（`ai/mock_mcp_server.py`），既是演示/测试用的服务端，也是「真实 MCP 应该长什么样」的协议参考实现。
- 说明：外部公共 3D 生成 MCP（如混元 3D、Tripo、Meshy、Blender MCP、3D AI Studio MCP 等）的**工具名与参数各不相同**，HomeLens 通过配置项 `tool` / `vision_tool` 指定要调用的工具，并对入参/出参做了最小约定（见 §3）；若某服务的参数 schema 不同，需要按其文档做一层薄适配（见 §7）。

## 1. 三个内置 3D AI 服务

| Provider ID | 类型 | 默认状态 | 用途 |
| --- | --- | --- | --- |
| `builtin` | 内置程序化生成器 | 启用，无配置 | 离线：按物品类别与尺寸用程序生成 L2 示意比例 GLB；走位视频的「识别」由内置演示识别器返回示例三居室布局（`recognition.mode = "demo"`，UI 与日志明确标注） |
| `mock_mcp` | 走真实 MCP 协议的本地服务 | 启用，默认 `http://127.0.0.1:8766/mcp` | 验证完整 MCP 链路：`generate_object` 返回程序化 GLB（base64），`analyze_walkthrough` 返回示例布局（演示识别器） |
| `custom_mcp` | 任意外部 MCP Server | 默认禁用 | 在「接入中心」或 `POST /api/ai/providers/custom_mcp` 填 `label` / `endpoint` / `token` / `tool` / `vision_tool` 后启用 |

`mock_mcp` 配置字段：`endpoint`、`token`（secret）、`tool`（默认 `generate_object`）、`vision_tool`（默认 `analyze_walkthrough`）、`auto_start`（应用启动时自动拉起本地 Mock；若 8766 端口已被占用则跳过并保留既有服务，测试/开发可单独运行 `python -m homelens mock-mcp`）。

配置接口：

```
GET  /api/ai/providers                  # 列表（secret 清空，返回 secrets_set）
POST /api/ai/providers/<id>             # {"enabled": true, "config": {...}} 保存并可选启停
POST /api/ai/providers/<id>/test        # {"config": {...}} 可选临时配置；测试 MCP initialize + tools/list
```

`test` 成功时返回服务端 `serverInfo.name` 与可用工具列表；失败返回中文原因（endpoint 非法、连接失败、401、工具不存在等）。

## 2. 协议细节（`ai/mcp_client.py`）

- 传输：**Streamable HTTP**。单一 endpoint（如 `http://host:8766/mcp`），POST JSON-RPC 2.0 消息；响应同时支持 `application/json` 与 `text/event-stream`（SSE 分块中提取匹配 `id` 的 JSON-RPC 响应）。
- 握手：`initialize`（`protocolVersion: "2025-03-26"`, `clientInfo: {name:"HomeLens", version:"0.2.0"}`）→ 记录响应头 `Mcp-Session-Id` → 发送 `notifications/initialized`。
- 调用：`tools/list` 获取工具；`tools/call`（`{name, arguments}`）执行。之后每个请求带 `Mcp-Session-Id` 与 `MCP-Protocol-Version` 头，可选 `Authorization: Bearer <token>`。
- 容错：会话过期（HTTP 404）时自动重新 `initialize` 并重试一次；工具返回 `isError: true` 抛 `MCPToolError`；网络失败抛 `MCPConnectionError`；所有错误最终在 HTTP 层映射为 **502** 并在任务日志中记录原因。
- 结果解析：`tools/call` 的 `content: [{type:"text", text:"..."}]` 中的文本会被当作 JSON 解析为 dict（也兼容 `structuredContent`）。

## 3. 工具约定（入参 / 出参）

### 3.1 物体生成工具（配置项 `tool`，默认名 `generate_object`）

入参（HomeLens 发送）：

```json
{
  "category": "sofa",
  "label": "沙发",
  "size": [2.2, 0.85, 0.95],
  "views": ["data:image/jpeg;base64,..."]   // 可选：多视角参考图（仅当管线有参考图时传）
}
```

出参：工具结果文本为 JSON 对象，至少包含下列之一：

```json
{ "glb_base64": "Z2xURgIAA...", "generator": "hunyuan3d", "views_used": 1 }
```

或

```json
{ "glb_url": "https://.../sofa.glb" }
```

（解析顺序：`glb_base64` → `glb_url` 或 `url`。）

- `glb_base64` 为标准 GLB 2.0 的 Base64；给 `glb_url`/`url` 时由 HomeLens 直接 `GET` 下载（上限 80 MB）。Mock 与单元测试覆盖的是 `glb_base64` 路径，`glb_url` 路径已实现但未有端到端测试。
- 返回的字节会经过 `inspect_glb()` 结构校验，不合法即任务失败并在日志说明。
- Mock 的 `generate_object` schema：`{category: string(必填), label?: string, size?: [w,h,d], color?: "#RRGGBB", views?: string[]}`，返回 `{glb_base64, generator:"homelens-mock-3d-mcp", triangles, views_used}`。

### 3.2 视频理解工具（配置项 `vision_tool`，可选）

仅「走位视频」来源需要：配置了 `vision_tool` 的 MCP 服务会在抽帧后被调用；未配置则任务直接报错提示「该 3D AI 服务未配置视频理解工具名」（`custom_mcp` 默认 `vision_tool` 为空；`builtin` 与 `mock_mcp` 内置演示识别器）。

入参（HomeLens 发送）：

```json
{
  "frames": ["frame_01.jpg", "frame_02.jpg"],
  "name": "视频识别户型",
  "rooms_hint": 5
}
```

> 当前 `frames` 为抽帧文件名列表（帧图已落盘在任务目录 `frames/` 下），用于真正走多模态的 MCP 时需按其约定改为 data URL / URL 列表——这是 §7 的适配点之一；Mock 与测试覆盖的是文件名列表。

出参：JSON 对象，至少含 `rooms` 与 `objects` 数组，字段与 `homelens_scan_v1` 相同（`rooms[].id/name/polygon/height`、`objects[].room_id/category/label/position/size/rotation_y/confidence`），可选：

```json
{
  "name": "我的家",
  "rooms": [...],
  "walls": [...],
  "objects": [...],
  "recognition": {
    "provider": "hunyuan3d-mcp", "tool": "analyze_walkthrough",
    "mode": "mcp", "frames_used": 2, "note": "由真实视频理解模型返回"
  }
}
```

- 工具返回的 `recognition` 会**原样保留**并写入任务结果与日志；若工具没给，HomeLens 补 `{provider, tool, mode:"mcp", frames_used}`。
- 演示识别器（`builtin` 与 `mock_mcp` 的 `analyze_walkthrough`）返回 `recognition.mode = "demo"`，结果面板与日志会显著提示「演示识别器 / 示例布局」，不会被误认为真实识别。

## 4. 任务管线（`ai/pipeline.py`）

### 4.1 入口

| 来源 `kind` | HTTP 入口 | 说明 |
| --- | --- | --- |
| `demo` | `POST /api/ai/jobs` `{"kind":"demo","provider":"builtin"}` | 一键示例户型（无需输入） |
| `scan` | `POST /api/ai/jobs` `{"kind":"scan","provider":"mock_mcp","payload":{...}}` | 3D 扫描 JSON（`homelens_scan_v1`，见 `house-package-v1.md` §8） |
| `video` | `POST /api/ai/jobs/upload?kind=video&provider=builtin&filename=walk.mp4`，raw body 为视频字节 | mp4 / mov / webm 等；返回 202 |

均返回 `202 {"ok": true, "job": {...}}`。任务也可由运行中的任务持久化恢复（服务重启时，上次处于 `queued/running` 的任务会被标为 `failed`，错误「服务重启，任务已中断」，最多恢复最近 60 条历史）。

### 4.2 状态机与进度

`status`: `queued → running → done | failed`

`step` 与阶段：

| step | 进度 | 行为 |
| --- | --- | --- |
| `queued` | 0 | 已创建，等待线程开始 |
| `preparing` | 3 | 准备任务目录 |
| `probing` | 8 | `scan`：校验扫描数据；`video`：`ffprobe` 读取时长/分辨率（拿不到 ffprobe 时用解析兜底，损坏视频 → failed） |
| `extracting_frames` | 16 | `video`：`ffmpeg -vf fps=1/2,scale=480:-2` 每 2 秒抽 1 帧，最多 8 帧到 `frames/frame_%02d.jpg`；缺少 ffmpeg 给出安装提示 |
| `analyzing` | 32 | `video`：调用 3D AI 服务的视频理解工具得到 `rooms/walls/objects`（`demo`/`scan` 直接使用布局数据） |
| `generating_objects` | 20 → 约 75 | 逐件物品调用 `generate_object`（`builtin` 本地程序化；`mcp` 走 `tools/call`），日志逐件记录进度与三角面数；随后由 `shell.py` 生成外壳 `scene/house.glb`、`preview.py` 生成顶视预览 |
| `packaging` | 78 | 写 `manifest.json` / `floorplan.json` / `objects/objects.json`，打包 `out/house_v1.zip` |
| `validating` | 90 | 把刚打好的 zip 再喂给 `import_package_bytes` 同款 `validate_zip_bytes()` 校验（防空包/坏包） |
| `done` / `failed` | 100 / — | 成功写入 `result`（统计、预览地址、包地址、识别信息、告警）；失败写入 `error` 与日志 |

每个节点 `_update()` 都会持久化 `job.json`、追加日志（最多保留 120 条）并 `publish("job_updated")` → SSE → 前端 650 ms 轮询/防抖渲染进度条与日志控制台。

### 4.3 任务对象（`public_job`）

```json
{
  "id": "job-1223-092938-3c1a",
  "kind": "video",
  "provider": "builtin",
  "provider_name": "内置程序化 3D 生成器",
  "status": "done",
  "progress": 100,
  "step": "done",
  "message": "3D 户型包已生成，可导入全屋",
  "logs": [{"ts": 1766..., "level": "info", "text": "开始任务：video，3D AI 服务：内置程序化 3D 生成器"}],
  "error": "",
  "meta": {"filename": "walkthrough.mp4", "size": 18432},
  "result": {
    "house_id": null, "name": "...", "stats": {"rooms": 5, "items": 23, "area_m2": 63.0, "triangles": 12345, "objects_generated": 23},
    "generator": {"provider": "builtin", "tool": "builtin.furniture", "mode": "procedural", "job_id": "..."},
    "recognition": {"provider": "builtin", "tool": "demo_layout", "mode": "demo", "frames_used": 2, "note": "..."},
    "video": {"duration": 4.2, "width": 320, "height": 240, "frames": 2},
    "warnings": ["识别结果来自演示识别器..."]
  },
  "preview_url": "/api/ai/jobs/<id>/preview",
  "package_url": "/api/ai/jobs/<id>/package",
  "importable": true,
  "created_at": 1766..., "updated_at": 1766...
}
```

（`zip_path` 等服务器本地路径在 `public_job` 中被移除。）

### 4.4 产物与导入

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/ai/jobs` | 最近任务列表（默认 15 条） |
| `GET /api/ai/jobs/<id>` | 任务详情 |
| `GET /api/ai/jobs/<id>/preview` | 任务预览 PNG |
| `GET /api/ai/jobs/<id>/package` | 下载 `house_v1.zip`（`Content-Disposition: attachment`） |
| `POST /api/ai/jobs/<id>/import` | 把该任务产物导入全屋（返回新 `house` 载荷与 `id`） |
| `POST /api/house/import`（raw zip） | 直接导入任意外部 `house_v1.zip` |

## 5. Mock 3D MCP Server

- 启动：应用内自动（`mock_mcp.auto_start`，端口 8766）或 `python -m homelens mock-mcp --host 127.0.0.1 --port 8766`；测试中可用 `MockMCP3DServer(host, port=0)` 随机端口。
- 实现：`initialize` / `notifications/initialized` / `tools/list` / `tools/call`，返回 `Mcp-Session-Id`，支持 `application/json`（并可 `force_sse=True` 走 SSE 响应）；`serverInfo = {name:"homelens-mock-3d-mcp", version:"0.2.0"}`，`protocolVersion: "2025-03-26"`。
- 工具：
  - `generate_object(category, label?, size?, color?, views?) → {glb_base64, generator, triangles, views_used}`（用 `twin3d/furniture.py` 程序化建模）。
  - `analyze_walkthrough(frames, rooms_hint?, name?) → {name, rooms, walls, objects, recognition:{mode:"demo", provider:"homelens-mock-3d-mcp", tool:"analyze_walkthrough", frames_used}}`（演示识别器：返回示例三居室布局）。
- 未知工具名返回 `isError: true` 与中文说明。

## 6. 对接真实 3D AI MCP 的步骤

1. 确认对方服务是 **Streamable HTTP** MCP（单 endpoint，POST JSON-RPC），并拿到 endpoint 与（如需要）Bearer Token；纯本地 stdio 类型的 MCP 需先用 `mcp-proxy` 之类转换成 HTTP。
2. 在「接入中心 → 3D AI 服务 → 自定义 3D AI MCP Server」填写：显示名称、Endpoint、Token、物体生成工具名、视频理解工具名（可留空），点「测试连接」——成功会列出该服务 `tools/list` 的工具名。
3. 若其物体生成工具的出参不是 `{glb_base64}` / `{glb_url}`，或入参不是 `{category,label,size}`：
   - 方案 A（推荐，成本最低）：用一层极薄的 MCP 网关/代理把工具签名改写成 §3 的约定（例如把 `text_to_3d(prompt)` 包成 `generate_object(category,label,size) → {glb_base64}`）。
   - 方案 B：在 `ai/providers.py` 的 `generate_object_bytes()` / `analyze_walkthrough()` 中为特定 provider 增加参数映射分支，并补 `tests/test_ai.py` 用例。
4. 视频路线：为 `vision_tool` 配一个真正能读图的工具（当前 `frames` 以文件名传递，若工具需要图片数据需按 §7 调整后使用）；没有真实视频理解工具时，建议用「3D 扫描 JSON」或直接导入外部工具生成的 `house_v1.zip`。
5. 接入后从「3D 生成」分别跑一遍示例/扫描/视频，确认任务日志、`generator.mode = "mcp"`、`recognition.mode` 与预览统计符合预期；**演示结果与真实结果的标注必须保留**（`recognition` 原样透传，HomeLens 不会把 demo 改写成真实）。

## 7. 当前边界与已知待适配点

| 项 | 现状 | 说明 |
| --- | --- | --- |
| 视频帧传参 | `frames` 为抽帧文件名列表（Mock/测试契约） | 真实多模态 MCP 通常需要图片字节（`data:image/jpeg;base64,...`）或可访问 URL；接入时在 `providers.analyze_walkthrough()` 把任务目录 `frames/*.jpg` 读成 data URL 即可 |
| `glb_url` / `url` | `MCPClient.decode_glb_result` 已实现下载（≤ 80 MB）；测试目前仅覆盖 `glb_base64` | 需保证 HomeLens 主机可访问该 URL |
| 工具名 | 通过 `tool` / `vision_tool` 配置，默认 `generate_object` / `analyze_walkthrough` | 不同厂商命名不同（如 `text_to_3d`、`generate_3d_model`），改配置即可 |
| 认证 | 支持 `Authorization: Bearer` | OAuth 类 MCP（需要浏览器登录换 token）尚未内置，需先离线换好 token 填入 |
| 3DGS / 照片级重建 | 未接入 | 资产包已白名单放行 `.spz`/`.ply`，前端渲染器待 M4 接入 |
| 真实 LiDAR 导入 | 未接入 | 当前扫描 JSON 为简化 `homelens_scan_v1` 结构；RoomPlan USDZ → JSON 的转换器待补 |

## 8. 排错

| 现象 | 可能原因与处理 |
| --- | --- |
| 测试连接失败（连接被拒绝 / 超时 / HTTP 错误） | endpoint/端口错误、对方未启动、被防火墙拦截；本地 Mock 检查 `python -m homelens mock-mcp` 是否已运行或 8766 被旧进程占用 |
| 测试连接报 401/403 | Token 填写错误或过期；secret 字段留空会保持旧值，换新值需重新输入 |
| 任务失败日志里工具执行 `isError`（提示工具不存在 / 参数错误） | `tool` 名称与该服务 `tools/list` 不一致，或参数不符合对方 schema；测试连接时会列出可用工具名，必要时按 §6 做适配 |
| 任务失败提示未配置「视频理解工具名」 | 该服务未配置 `vision_tool`；改用扫描 JSON 或填写并启用带视觉能力的真实工具 |
| 任务失败提示未找到 ffmpeg | 安装 ffmpeg 并加入 PATH，或改用示例/扫描 JSON |
| 任务失败提示视频无法探测 / 抽帧失败 | 上传的是图片或损坏文件；请上传 mp4/mov/webm 等视频 |
| 预览与预期不同（总是三居室示例） | 正在使用内置/内置演示识别器：结果会标注「演示识别器 / 示例布局」，请接真实 `vision_tool` 或改用扫描 JSON |
| 任务一直 queued | 查看服务端日志（任务线程异常会被捕获并写入 `task.error`）；重启后历史中断任务会被标为 `failed`，重新发起即可 |