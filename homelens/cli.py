"""HomeLens 命令行入口。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

from . import APP_NAME, __version__


def _safe_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def main(argv: list[str] | None = None) -> int:
    _safe_stdio()
    ap = argparse.ArgumentParser(prog="homelens", description=f"{APP_NAME} 全屋数字孪生 + 模块化智能家居控制")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="启动 Web 服务（默认 http://127.0.0.1:8765）")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--data", default=os.environ.get("HOMELENS_DATA") or os.path.join(os.getcwd(), "data"))
    p_serve.add_argument("--no-mock", action="store_true", help="不自动启动本地 Mock 3D MCP")
    p_serve.add_argument("--no-powerlens", action="store_true", help="关闭内嵌 PowerLens（电脑功耗与性能）模块")
    p_serve.add_argument("--no-powerlens-lan", action="store_true", help="只采集本机，不进行 PowerLens 局域网发现/聚合")

    p_sample = sub.add_parser("sample-zip", help="生成示例 house_v1.zip 资产包")
    p_sample.add_argument("out", help="输出 zip 路径")

    p_scan = sub.add_parser("scan-example", help="输出一份示例扫描 JSON（模拟 RoomPlan 导出）")
    p_scan.add_argument("out", help="输出 json 路径")

    p_mock = sub.add_parser("mock-mcp", help="单独启动 Mock 3D MCP Server")
    p_mock.add_argument("--host", default="127.0.0.1")
    p_mock.add_argument("--port", type=int, default=8766)

    args = ap.parse_args(argv)
    if args.cmd == "serve":
        from .server import serve_forever
        serve_forever(args.host, args.port, args.data, start_mock=not args.no_mock,
                      start_powerlens=not args.no_powerlens,
                      powerlens_lan=(False if args.no_powerlens_lan else None))
        return 0
    if args.cmd == "sample-zip":
        from .twin3d.sample import build_sample_package
        p = build_sample_package(args.out, source="demo", provider="builtin")
        print(f"已生成示例资产包：{p}（{p.stat().st_size} bytes）")
        return 0
    if args.cmd == "scan-example":
        from .twin3d.sample import example_scan_payload
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(example_scan_payload(), f, ensure_ascii=False, indent=2)
        print(f"已输出示例扫描 JSON：{args.out}")
        return 0
    if args.cmd == "mock-mcp":
        from .ai.mock_mcp_server import main as mock_main
        return mock_main(["--host", args.host, "--port", str(args.port)])
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())