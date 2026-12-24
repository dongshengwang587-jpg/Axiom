"""在后端目录运行 python -m app.entrance.web.create_user 用户名。"""

from __future__ import annotations

import argparse
import asyncio
from getpass import getpass
from pathlib import Path

from app.agent.config import get_settings
from app.agent.services.auth import AuthService
from app.agent.store.sqlstore.auth_store import AuthStore
from app.agent.store.store_runtime import database_path


async def create_user(username: str, password: str) -> None:
    sql_dir = get_settings().sql_dir
    Path(sql_dir).mkdir(parents=True, exist_ok=True)
    store = AuthStore(database_path(sql_dir))
    try:
        await store.init_db()
        await AuthService(store).create_user(username, password)
    finally:
        await store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="创建 TrainPilot 登录账号")
    parser.add_argument("username", help="用户名，可以使用邮箱地址")
    args = parser.parse_args()
    password = getpass("设置密码（12 至 256 个字符）：")
    if password != getpass("确认密码："):
        parser.error("两次密码输入不一致")
    try:
        asyncio.run(create_user(args.username, password))
    except ValueError as exc:
        parser.error(str(exc))
    print("账号已创建。")


if __name__ == "__main__":
    main()
