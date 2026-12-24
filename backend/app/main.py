"""TrainPilot 命令行入口。

用法：
    python -m app.main tui
    python -m app.main web --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trainpilot",
        description="启动 TrainPilot 的终端界面或 Web 服务。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("tui", help="启动终端交互界面")

    web_parser = subparsers.add_parser("web", help="启动 Web 后端")
    web_parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Web 服务监听地址（默认：127.0.0.1）",
    )
    web_parser.add_argument(
        "--port",
        type=int,
        default=8000,
        choices=range(1, 65536),
        metavar="1-65535",
        help="Web 服务监听端口（默认：8000）",
    )
    web_parser.add_argument(
        "--reload",
        action="store_true",
        help="开发模式下，代码变更时自动重启服务",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """解析命令行参数并启动指定端。argv 为空时读取系统命令行参数。"""
    args = _build_parser().parse_args(argv)

    if args.command == "tui":
        # 延迟导入，避免仅查看帮助或启动 Web 时加载 TUI 依赖。
        from backend.app.entrance.tui.scripts.run_tui import main as run_tui

        asyncio.run(run_tui())
        return 0

    if args.command == "web":
        import uvicorn

        uvicorn.run(
            "app.entrance.web.main:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
        return 0

    # 子命令由 argparse 限定；保留防御性分支，便于静态类型检查。
    raise RuntimeError(f"未知启动命令：{args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
