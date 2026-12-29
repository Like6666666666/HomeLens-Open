# HomeLens Android APK（v0.5.7）

把 HomeLens 全屋镜（含内嵌 PowerLens 电脑功耗 / 性能模块）封装为可独立运行的 Android APK：

- **不需要电脑端常驻服务**：APK 内置 Python 3.12 运行时（Chaquopy 17.2.0）和完整 `homelens` 包，启动时在手机进程内拉起 HomeLens HTTP 服务（仅监听 `127.0.0.1` 随机端口）。
- **原生 WebView 全屏界面**：加载 `http://127.0.0.1:<port>/`，拥有完整功能：总览、3D 全屋（Three.js）、设备、功耗 / 性能（内嵌 PowerLens）、接入中心、3D 生成。
- **内置示例三居室模型**：`homelens/assets/sample_house.zip` 随 APK 打包；首次安装或从 0.3.x 升级后由 `android_bridge.ensure_bundled_house()` 自动导入一次（5 空间 / 23 物品 / 63㎡），`data/config.json` 的 `bundled_house.tag=sample-v1` 标记避免覆盖后续自己导入的户型。
- **v0.4.0 新交互**：3D 全屋 / 设备 / 功耗页「设备 → 房间 → 设备 3D 模型」两级聚焦、右侧设备详情（开关 / 功耗 / 性能）、360° 拖拽视角。
- **v0.5.1 新增**：① 手机功耗总耗电——`MainActivity` 每 3 秒把电量、充电状态、温度、亮屏状态写入 `filesDir/data/android_env.json`，`android_bridge` 通过 `HOMELENS_ANDROID_ENV` 交给 PowerLens 合并到本机节点，总览 / 功耗页 / 局域网设备表 / 手机设备详情展示；② DeepSeek 大肥鱼 3D 角色——按扫地机器人、手机亮屏、Steam 进程、夜深 23:00–06:00 自动切换状态；预留 `POST /api/fish/signal` 接收后续鸿蒙手表睡眠信号（`watch_sleep` 穿睡衣盖被子睡觉 💤）；③ 右上角 UA 更新为 `HomeLensAndroid/0.5.1`。
- **v0.5.2 更新**：DeepSeek 大肥鱼三视图立牌式 3D 角色——`web/static/bigfish/` 内 `front.png` / `side.png` / `back.png` 为透明立绘，`sleep.png` 为同角色睡衣限定立绘；前端 `fish3d.js` 以三向立牌 + 3D 蓬松被子 / 枕头 / 道具呈现，APK 内离线可用。
- **v0.5.3 更新**：功耗页新增「局域网功耗上传同步」卡片。同一 Wi-Fi 下电脑端用 `python -m homelens serve --host 0.0.0.0` 启动作为接收端，APK 在功耗页点「检测局域网」发现电脑（或手动填 `电脑IP:8765`）→「立即上传」/ 开启自动上传，即可把手机功耗、电量、亮屏状态、今日耗电同步到电脑端 HomeLens，电脑端并入总功耗、手机总耗电卡片并联动大肥鱼（亮屏 → 玩手机）。APK 内置服务仍只监听 `127.0.0.1`，只能作为上传端，不能作为接收端；右上角 UA 更新为 `HomeLensAndroid/0.5.3`。
- **v0.5.4 修复（启动崩溃 `ModuleNotFoundError: No module named 'PIL'`）**：`homelens/twin3d/preview.py` 在包导入时就会 `from PIL import Image...`，而 v0.3.0–v0.5.3 的 `chaquopy.pip` 只装了 `psutil`，APK 内没有 Pillow，导致服务启动即失败（与 HarmonyOS 4.x / ColorOS 无关，所有 Android 机型都会中招）。本版在 `app/build.gradle` 增加 `install "pillow==11.0.0"`（Chaquopy 官方索引 `cp312 / android_24`，arm64-v8a 与 x86_64 原生库已打入 APK）；同时把 `preview.py` 的 Pillow 导入改为可选并新增纯 Python PNG 降级渲染，即使 Pillow 加载异常也不会阻断启动；补充 Android 系统中文字体路径 `/system/fonts/NotoSansCJK-Regular.ttc` 等；启动失败提示改为通用文案；UA 更新为 `HomeLensAndroid/0.5.4`。
- **v0.5.7 UI 修复（部分按钮点不动）**：① 手机端顶部导航从横向滚动条改为「品牌 + 3×2 网格」，6 个页签全部在屏幕内可见可点（此前 390px 屏幕只露出前 3 个，其余溢出到屏幕外）；② 触摸期间（`pointerdown` 到抬起后 350ms）暂停 `refreshPcCard` / 总览 `refreshDevices` 等会整块替换 innerHTML 的定时刷新，避免按钮在点击过程中被重建导致点击丢失；③「电脑功耗与性能」卡片里的「📍 3D 定位」按钮移出动态内容区到静态卡片头部，每 2 秒刷新不再销毁按钮；④ 增加 `touch-action: manipulation` 与点击高亮。UA 更新为 `HomeLensAndroid/0.5.7`。
- **v0.5.6 修复（启动后一直转圈）**：v0.5.5 虽然已能启动本地服务并加载网页，但 `MainActivity.onPageFinished()` 只把 `statusView`（文字）设为 `GONE`，没有隐藏它的父容器 `splash`（整屏深色背景 + `ProgressBar`），导致启动页和转圈一直盖在 WebView 上。本版在 `onPageFinished()` 中隐藏整个 `splash` 容器与 `ProgressBar` 后显示 WebView；`MainActivity` 调用 `android_bridge.start(dataDir, "127.0.0.1", 0, true)` 显式启用延迟 PowerLens；UA 更新为 `HomeLensAndroid/0.5.6`。
- **v0.5.5 启动加固（针对 v0.5.4 装后仍闪退 / 卡在「正在启动本地服务…」）**：① `twin3d/preview.py` 的 Pillow 改为彻底懒加载——`import homelens.twin3d.preview` / 启动服务不再触碰 PIL，只有真正渲染 2D 户型预览图时才导入，任何加载异常都退回纯 Python PNG 渲染；② `server.py` 的 `HomeLensServer.server_bind()` 跳过 Python 3.12 默认的 `socket.getfqdn()` 反向 DNS，避免手机无网 / DNS 异常时阻塞绑定；③ Android 上内嵌 PowerLens 改为延迟模式——先创建 HTTP 服务并把端口返回给 WebView，再由后台线程调用 `app.enable_powerlens()` 启用 psutil / 网卡枚举 / UDP 监听，初始化慢不再卡首屏；④ 启动页每 400ms 读取 `filesDir/data/boot_stage.txt`，实时显示 `HomeLens v0.5.5` 与当前阶段（初始化 Python 运行时… → 加载 HomeLens 启动桥… → 启动 HomeLens 本地服务… → 服务已就绪，正在加载页面…）；若仍失败，启动页会显示具体 Java 异常（含 `No module named 'PIL'` 等），请截图反馈。UA 更新为 `HomeLensAndroid/0.5.5`。
- **内嵌 PowerLens**：psutil 7.1.3 Android wheel（`cp312 / android_24`，arm64-v8a 与 x86_64）采集手机/平板本机功耗与性能；手机电池的 `/sys/class/power_supply` 若可读会走实测 / 半实测，否则回退到模型估算；同时监听 UDP 48770 与其他 HomeLens / PowerLens 节点互相发现并聚合全域总功耗（MainActivity 已申请 `MulticastLock`）。

## 产物

- `dist/HomeLens-v0.5.7.apk`（构建后同时复制到项目根 `HomeLens-v0.5.7.apk`）
- 包名：`com.homelens.app`；版本：`0.5.7`（versionCode 10）；minSdk 24（Android 7.0+）；targetSdk 35
- 架构：`arm64-v8a`、`x86_64`（Python 3.12 仅支持 64 位）
- 签名：Android Debug 签名（`apksigner` 校验通过，v2 签名）；自用侧载安装，上架需换正式签名

## 构建依赖

| 工具 | 版本 / 路径 |
| --- | --- |
| JDK | 17（`JAVA_HOME`） |
| Android SDK | `platforms;android-35`、`build-tools;35.0.0`、`platform-tools`（`ANDROID_HOME`） |
| Gradle | 8.9（已带 wrapper：`android/gradlew`） |
| Android Gradle Plugin | 8.7.3 |
| Chaquopy | 17.2.0 |
| 构建机 Python | 3.12（`app/build.gradle` 的 `buildPython` 默认 `/opt/python3.12/bin/python3.12`，按需修改） |

```bash
cd android
ANDROID_HOME=/path/to/android-sdk JAVA_HOME=/path/to/jdk17 ./build_apk.sh
# 或：./gradlew assembleDebug
# 产物：app/build/outputs/apk/debug/app-debug.apk → dist/HomeLens-v0.5.7.apk
```

构建时 Gradle 任务 `syncPython` 会把仓库里的 `homelens/` 包（含 `web/`、内嵌 `powerlens/` 与 `assets/sample_house.zip`）同步到 `app/build/generated/python/homelens/`，无需维护两份源码。`chaquopy.extractPackages("homelens")` 保证 APK 首次导入时把包（含 `web/index.html`、`static/power.js`、`assets/sample_house.zip` 等）解压到真实文件系统，`server.py` 的 `Path(__file__).parent / "web"` 可直接读取。

## 安装

```bash
adb install -r HomeLens-v0.5.7.apk
```

或把 APK 发到手机（Android 7.0+，64 位），在文件管理器里点击安装并允许「安装未知来源应用」。首次打开会花 5–20 秒初始化 Python 运行时（启动页显示「HomeLens v0.5.7 · 正在启动本地服务…」及当前阶段文字，如「初始化 Python 运行时…」「服务已就绪，正在加载页面…」），随后进入 HomeLens 总览。数据保存在应用私有目录 `filesDir/data`（卸载会清除；重开应用自动重启本地服务，平台配置 / 户型 / 节点身份保留在应用内）。

## 架构

```
MainActivity (Java)
  ├─ 申请 MulticastLock，创建全屏 WebView + 启动等待界面
  ├─ 每 3 秒写 android_env.json（电量 / 充电 / 温度 / 亮屏）→ HOMELENS_ANDROID_ENV
  ├─ 每 400ms 读 data/boot_stage.txt → 启动页显示版本号与当前启动阶段
  ├─ 后台线程：Python.start(AndroidPlatform) → Python.getModule("homelens.android_bridge")
  │     └─ android_bridge.start(filesDir/data) → homelens.server.create_server(127.0.0.1, 0)
  │           ├─ HomeCore + demo 平台 + 3D 户型/生成 + FishStateService（先跳过 PowerLens，快速返回端口）
  │           ├─ 返回实际端口后，后台线程 app.enable_powerlens() 启用 PowerService（psutil + UDP 48770 + android_env）
  │           └─ 各阶段写入 data/boot_stage.txt，异常时 MainActivity 显示完整报错页
  └─ WebView.loadUrl("http://127.0.0.1:<port>/")
        ├─ onShowFileChooser → 系统文件选择器（走位视频 / 扫描 JSON / house_v1.zip）
        ├─ 外链交给系统浏览器；返回键先 WebView 后退
        └─ SSE /api/events、/api/powerlens/stream 实时刷新
```

## 已知限制（APK 形态）

- **未在真实 Android 真机/模拟器上运行验证**：云构建环境无 KVM/设备，已完成 Gradle 构建、`apksigner` 校验、`aapt2` 检查、APK 内 `assets/chaquopy/app.imy` 布局检查与「解压后的 Python 桥 + Web 服务」宿主机模拟启动测试；真机首启请留意日志，如遇机型专有问题请反馈。
- **FFmpeg 未内置**：3D 生成的「走位视频」来源依赖 `ffmpeg` 抽帧，在 APK 中会明确报错（提示缺少 ffmpeg）；内置示例户型、3D 扫描 JSON、Mock/Builtin 生成、3D 全屋、设备控制、功耗 / 性能页均可用。后续可改用 Android `MediaMetadataRetriever` 抽帧或内置 ffmpeg 库。
- **后台保活**：当前没有前台 Service/通知，应用切后台被系统回收后本地服务随进程结束，重新打开会恢复；如需要可后续加前台服务。
- **手机端显示**：界面为桌面 Web 应用，已补充宽度 ≤700px 的功耗页防横向溢出适配；手机竖屏下总览 / 设备 / 3D 场景建议横屏或平板体验更佳。
- **调试签名**：当前为 debug 签名，自用侧载可直接安装；如需分发请配置 release keystore 并 `assembleRelease`。
- **大肥鱼“玩手机”判定**：亮屏即视为使用中，HomeLens 自身在前台时也会命中 `phone` 场景；后续可加前台包名判断排除自身。
- **鸿蒙手表睡眠**：目前由 `POST /api/fish/signal` 或侧栏手动场景预置，真实鸿蒙手表端后续开发。
- **局域网功耗上传同步**：APK 内置 HTTP 服务只监听 `127.0.0.1`，因此 APK 只能作为上传端向同一 Wi-Fi 下监听 `0.0.0.0` 的电脑端 HomeLens 推送数据（手机 → 电脑可用，电脑 → 手机不可用）；需同一局域网且未开启 AP 隔离，跨网段请手动填 `IP:端口`。
