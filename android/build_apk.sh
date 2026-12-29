#!/usr/bin/env bash
# 构建 HomeLens Android 调试 APK（Chaquopy 内嵌 Python 3.12 + psutil 7.1.3）
# 依赖：JDK 17、Android SDK（platforms;android-35、build-tools;35.0.0）、Python 3.12（含 venv/pip 可用）
# 用法：ANDROID_HOME=/path/to/android-sdk JAVA_HOME=/path/to/jdk17 ./build_apk.sh
set -euo pipefail
cd "$(dirname "$0")"

if [[ -z "${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}" ]]; then
  echo "错误：请先设置 ANDROID_HOME（Android SDK 路径）" >&2
  exit 2
fi
if [[ -z "${JAVA_HOME:-}" ]]; then
  echo "错误：请先设置 JAVA_HOME（JDK 17 路径）" >&2
  exit 2
fi
if ! command -v python3.12 >/dev/null 2>&1 && [[ ! -x /opt/python3.12/bin/python3.12 ]]; then
  echo "警告：未找到 python3.12，Chaquopy buildPython 默认指向 /opt/python3.12/bin/python3.12，请按本机路径修改 app/build.gradle" >&2
fi

./gradlew --no-daemon --console=plain assembleDebug

APK="app/build/outputs/apk/debug/app-debug.apk"
VERSION="$(sed -n 's/.*versionName "\([^"]*\)".*/\1/p' app/build.gradle | head -1)"
mkdir -p dist
OUT="dist/HomeLens-v${VERSION}.apk"
cp "$APK" "$OUT"
echo "APK 已生成：$OUT ($(du -h "$OUT" | cut -f1))"
