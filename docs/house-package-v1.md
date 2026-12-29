# 户型资产包规范 `house_v1`

`house_v1` 是 HomeLens 与外部 3D AI 工具（Blender / 扫描 App / 自研 MCP）之间的**唯一交换格式**：一个自包含的 `.zip`，导入即可在「3D 全屋」看到户型、房间与每一件物品；导出/下载的也是同格式，可再次导入或交给别的工具二次加工。

- 单位：米；坐标系：右手系，`+Y` 向上，地面为 `y = 0`，平面坐标为 `[x, z]`。
- 入口：界面「3D 生成 → 直接导入 house_v1 资产包」、`POST /api/house/import`（raw zip 或 `{"job_id": "..."}`）、`python -m homelens sample-zip out.zip` 可生成示例包对照。

## 1. 包结构

```
manifest.json            # 必需：元信息
floorplan.json           # 必需：房间多边形与墙体
objects/objects.json     # 必需：物品清单
objects/<name>.glb       # 每件带 mesh 的物品的模型（GLB 2.0）
scene/house.glb          # 必需：户型外壳（地板/墙体/门窗）整体模型
preview.png              # 可选：顶视预览（PNG，前端与封面上展示）
objects/xxx.spz|.ply     # 可选：为 3DGS 预留（后缀白名单放行，前端暂不渲染）
```

示例包（`sample-zip`）共 28 个文件：5 个房间、23 件物品、63.0 ㎡，`objects_generated = 7`（其余 16 件为内置程序化家具模板）。

## 2. `manifest.json`

```json
{
  "schema_version": "house_v1",
  "house_id": "house-20261223-093612",
  "name": "示例三居室（9m × 7m）",
  "units": "m",
  "up_axis": "Y",
  "created_at": "2026-12-23T09:36:12",
  "source": "demo",
  "generator": {
    "provider": "builtin",
    "tool": "builtin.furniture",
    "mode": "procedural",
    "job_id": null
  },
  "stats": { "rooms": 5, "items": 23 },
  "license_note": "AI 程序化生成的家具/家电模型为示意比例（L2），可导入后手动微调。"
}
```

| 字段 | 必需 | 约束 |
| --- | --- | --- |
| `schema_version` | ✅ | 必须等于 `"house_v1"` |
| `name` | ✅ | 非空字符串 |
| `units` | ✅ | 必须为 `"m"` |
| `up_axis` | ✅ | 必须为 `"Y"` |
| `source` | ✅ | `demo` / `scan` / `video` / `manual` 之一（来源渠道） |
| `generator` | ✅ | 对象，`generator.provider` 非空（如 `builtin`、`mock_mcp`、`custom_mcp` 的名称）；可带 `tool`、`mode`、`job_id` |
| `house_id` / `created_at` / `stats` / `license_note` | 可选 | 导入时会重新生成服务器侧 `house-…` 目录 ID，`manifest.house_id` 仅作来源记录 |

## 3. `floorplan.json`

```json
{
  "rooms": [
    {
      "id": "living_room",
      "name": "客厅",
      "polygon": [[0, 0], [5, 0], [5, 4.5], [0, 4.5]],
      "height": 2.72
    }
  ],
  "walls": [
    {
      "id": "ext_north",
      "start": [0, 0],
      "end": [9, 0],
      "thickness": 0.2,
      "height": 2.72,
      "openings": [
        { "type": "window", "offset": 1.0, "width": 2.0, "height": 1.45, "sill": 0.85 }
      ]
    }
  ]
}
```

### rooms（必需，1–60 个）

| 字段 | 必需 | 约束 |
| --- | --- | --- |
| `id` | ✅ | 非空且在包内唯一；物品的 `room_id` 必须引用它 |
| `name` | ✅ | 非空；与设备 `room` 同名的房间会自动关联 `device_ids`（用于总览/绑定候选） |
| `polygon` | ✅ | 3–64 个 `[x, z]` 顶点（简单多边形，闭合由系统自动补），鞋带面积需在 **0.5–2000 ㎡** 之间，且不得有重复相邻顶点 |
| `height` | 可选（默认 2.7） | 1.8–5.0 米 |

> 房间 ID 建议用英文下划线命名（如 `living_room`、`master_bedroom`），`name` 用中文展示名（如「客厅」）。

### walls（可选，≤ 300 段）

不提供 `walls` 时，系统会按各房间多边形自动生成外墙与隔墙（`scan` 来源会给出提示或自动补全）；要精确还原门窗洞口时再显式给出。

| 字段 | 必需 | 约束 |
| --- | --- | --- |
| `id` | ✅ | 非空唯一 |
| `start` / `end` | ✅ | `[x, z]`，线段长度需足够（过短会报错） |
| `thickness` | 可选（默认 0.12） | 0.04–0.6 米 |
| `height` | 可选（默认 2.7） | 1.8–5.0 米 |
| `openings` | 可选（≤ 20/段） | `type ∈ {door, window, opening}`；`offset`（沿墙起点起的距离）、`width`、`height`、`sill`（窗台高，门通常为 0） |

## 4. `objects/objects.json`

```json
{
  "items": [
    {
      "id": "living_sofa",
      "room_id": "living_room",
      "category": "sofa",
      "label": "沙发",
      "position": [1.55, 0, 0.78],
      "size": [2.2, 0.85, 0.95],
      "rotation_y": 0,
      "source": "detected",
      "confidence": 0.95,
      "mesh": "objects/living_sofa.glb"
    }
  ]
}
```

| 字段 | 必需 | 说明 |
| --- | --- | --- |
| `items` | ✅ | 数组，≤ 1500 项 |
| `id` | ✅ | 唯一；绑定关系（物品 ↔ 设备）按它保存 |
| `room_id` | ✅ | 必须存在于 `floorplan.rooms` |
| `category` | ✅ | 家具/物品类别（自由字符串，前端按内置图标表展示：`sofa`、`bed`、`table`、`chair`、`coffee_table`、`tv`、`ac`、`fridge`、`lamp`、`wardrobe`、`sink`、`toilet`、`shower`、`counter`、`nightstand`、`desk`、`plant`、`washing_machine`、`water_heater`、`bookshelf`，未知类别用默认图标） |
| `label` | ✅ | 中文展示名 |
| `position` | ✅ | `[x, y, z]`，物品中心落地位置（`y` 为底面高度，通常 0） |
| `size` | ✅ | `[宽, 高, 深]`，三个正数且 ≤ 20 米 |
| `rotation_y` | 可选（默认 0） | 绕 Y 轴旋转弧度 |
| `source` | 可选（默认 `generated`） | `detected`（识别）/ `generated`（AI 生成）/ `library`（库模型）/ `manual`（手工） |
| `confidence` | 可选 | 0–1，识别置信度（UI 以百分比展示） |
| `bbox` | 可选 | 6 个数字 `[minx, miny, minz, maxx, maxy, maxz]` |
| `mesh` | 可选 | 包内 `.glb` 的相对路径，必须真实存在；缺省时前端只显示占位盒（`size` 尺寸） |

### GLB 要求

- 标准 glTF 2.0 二进制（魔数 `glTF`，版本 2，含 JSON 块；`inspect_glb()` 会解析并统计节点/三角形/材质）。
- 坐标：`+Y` 向上，模型底面位于 `y = 0`，原点在物品中心；建议单件 ≤ 5 万三角形，贴图内嵌或省略。
- 每件物品一个独立 `.glb`（便于单独替换为真实扫描/AI 生成的高精度模型）。

## 5. `scene/house.glb`

- 户型外壳整体模型：地板（按房间多边形挤出薄板、不同房间不同底色）、墙体（带门窗洞口的盒段）、门窗玻璃/门框、踢脚线等。
- 由 `twin3d/shell.py` 依据 `floorplan.json` 程序化生成；外部工具也可直接提供自己的外壳 GLB（只要与户型坐标一致）。
- 前端直接加载 `/media/<house-id>/scene/house.glb`；房间名标签由 `floorplan.rooms` 的质心投影生成，不依赖 GLB 内节点命名。

## 6. `preview.png`

- 可选；若存在，必须是 PNG（校验 PNG 文件头 `\x89PNG\r\n\x1a\n`）。`house.glb` 生成管线会自动用纯 Python 渲染一张顶视预览（房间底色、墙线、物品色块与名称、图例与面积），并把 `preview.png` 打入 zip；也可由外部工具自带。

## 7. 校验规则与安全限制

导入（`POST /api/house/import`、任务产物自动导入前、`validate_zip_bytes`）统一执行以下检查，失败返回 **HTTP 400** 且 `details` 逐条列出原因（最多展示前 5 条）：

| 类别 | 规则 |
| --- | --- |
| 压缩包体积 | raw zip ≤ 300 MB；解压后总大小 ≤ 300 MB |
| 条目数 | ≤ 600；**禁止重复条目**（含归一化后重名） |
| 路径安全 | 仅相对 POSIX 路径；拒绝 `..`、绝对路径、反斜杠 `\`、盘符（`C:`）、NUL 字符；**不使用 `zipfile.extractall()`**，而是按白名单校验后由程序把字节写为普通文件（不会创建链接/设备文件），并校验实际解压长度与声明一致以防 zip 炸弹 |
| 后缀白名单 | `.json` / `.glb` / `.png` / `.jpg` / `.jpeg` / `.spz` / `.ply`（`.exe`、`.js`、`.html` 等一律拒绝） |
| JSON 大小 | 单个 JSON ≤ 5 MB；必须是合法 UTF-8 JSON |
| 必需文件 | `manifest.json`、`floorplan.json`、`objects/objects.json`、`scene/house.glb` 缺一不可 |
| schema | 见 §2–§4 全部字段约束（`schema_version`、`units`、`up_axis`、房间/墙体/物品字段、引用存在性） |
| GLB | `scene/house.glb` 与 `objects/*.glb` 均需通过 `inspect_glb()` 结构校验（魔数/版本/块长度/JSON 可解析） |
| 预览图 | `preview.png` 必须是 PNG 文件头 |
| 引用完整性 | `items[].mesh` 指向的 `.glb` 必须在包内存在 |

校验通过的包解压到 `<data_dir>/houses/<新 house-id>/`（`house-YYYYMMDD-HHMMSS-xxxx`，由服务器生成），记录导入时间与 `house.json`，再把 `current_house.json` 指向新户型。任何一步失败都不会破坏当前已导入的户型；历史户型目录保留在 `houses/` 下（每次导入都会生成新的 `house-id`）。

## 8. 3D 扫描 JSON（管线的输入格式，非资产包）

当来源为「3D 扫描 JSON」时，管线接受的简化输入如下（`python -m homelens scan-example scan.json` 可导出示例）：

```json
{
  "scan_version": "homelens_scan_v1",
  "name": "示例三居室（9m × 7m）",
  "scanner": "RoomPlan（示例数据）",
  "rooms": [
    { "id": "living_room", "name": "客厅", "polygon": [[0, 0], [5, 0], [5, 4.5], [0, 4.5]], "height": 2.72 }
  ],
  "walls": [],
  "objects": [
    { "room_id": "living_room", "category": "sofa", "label": "沙发", "position": [1.55, 0, 0.78], "size": [2.2, 0.85, 0.95], "rotation_y": 0, "confidence": 0.95 }
  ]
}
```

- `rooms` 必需（结构同 `floorplan.rooms`）；`walls`、`objects` 可选；未给 `walls` 时自动生成外墙（日志提示）。
- 管线随后对每件物品调用 3D 生成服务（`generate_object`）得到 `objects/<id>.glb`，生成外壳 `scene/house.glb`、预览图与 `manifest.json`，打包成标准 `house_v1.zip`。
- **真实 LiDAR 设备（iPhone/iPad RoomPlan、LiDAR 扫描仪）的 USDZ/网格导出尚未内置转换器**，属于后续里程碑（M4）扩展点；当前可将扫描结构整理为上述 JSON 导入，或直接提供完整 `house_v1.zip`。

## 9. 导入后行为

- 预览：显示房间数、物品数、总面积、包大小、生成方式与来源标签（示例/演示识别器结果会显式标注）。
- 「导入到全屋 3D」后切到 3D 全屋：场景重建（外壳 + 每件物品 GLB）、房间标签与筛选、物品清单就绪。
- 物品详情可把任意在线设备绑定到该物品：`bindings` 是 `item_id → device_id` 的映射，一个物品同一时间只绑定一台设备（再绑会替换）；同一台设备也可绑定到多个物品，设备卡片上会显示「已绑定到 3D 物品：…」。绑定后物品详情直接渲染该设备的控制控件与遥测。
- 导出/下载：`GET /api/ai/jobs/<id>/package` 或示例包 `GET /api/house/sample.zip` 得到同格式 zip，可分享给他人或交给其它 3D AI 工具继续加工。

## 10. 版本演进

- 当前唯一版本为 `house_v1`；未知 `schema_version` 直接拒绝。
- 兼容扩展约定：新增可选字段应被旧版本忽略；破坏性变更需提升为 `house_v2` 并在 `twin3d/schema.py` 中并行保留校验分支。
- `objects/*.spz` / `*.ply` 是为 3D Gaussian Splatting 预留的白名单通道（校验时允许存在且不阻止导入），前端渲染器尚未接入。