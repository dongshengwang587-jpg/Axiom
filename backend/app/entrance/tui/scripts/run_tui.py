"""Training Agent MVP — TUI 控制台入口。

用法:
    python scripts/run_tui.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# 将项目根目录加入 Python 路径，确保 scripts/ 下运行时也能导入 app 模块
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.log.logconfig import setup_logging
from app.agent.config import get_settings
from app.agent.bootstrap import create_app
from app.entrance.tui.app import TrainingAgentTUI


async def main() -> None:
    settings = get_settings()
    setup_logging(log_dir=settings.log_dir)
    async with create_app() as runtime:
        app = TrainingAgentTUI(runtime)
        await app.run_async()


