from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path
from typing import TypedDict

from app.agent.domain.dto import WorkSpaceQuery
from app.agent.repositories.workspace_repo import WorkSpaceRepo

logger = logging.getLogger(__name__)


class WorkSpace_QueryResult(TypedDict):
    conversation_id: str
    workspace_name: str
    workspace_path: str


class WorkSpaceService:
    def __init__(
        self,
        workspace_repo: WorkSpaceRepo,
        workspace_dir: str | Path | None = None,
    ) -> None:
        self.workspace_repo = workspace_repo
        self.workspace_root: Path | None = (
            Path(workspace_dir).resolve() if workspace_dir else None
        )
        self._lock = asyncio.Lock()

    async def create_workspace(self, conversation_id: str, storage_path: str) -> None:
        await self.workspace_repo.create_workspace(conversation_id, storage_path)

    async def delete_workspace(self, conversation_id: str) -> None:
        await self.workspace_repo.delete_workspace(conversation_id)

    async def ensure_workspace(
        self,
        conversation_id: str,
        workspace_dir: str | Path | None = None,
    ) -> Path:
        """幂等创建或恢复指定会话的工作区目录（含 log 子目录）及持久化记录。"""
        if not conversation_id or not conversation_id.strip():
            raise ValueError("缺少当前会话 ID，无法创建工作区")
        base_root = (
            Path(workspace_dir).resolve()
            if workspace_dir
            else self.workspace_root
        )
        async with self._lock:
            existing = await self.query_workspace(conversation_id)
            if isinstance(existing, dict):
                path = Path(existing["workspace_path"]).resolve()
                if base_root is not None and (
                    not path.is_relative_to(base_root) or path == base_root
                ):
                    raise PermissionError("会话工作区不在允许的目录中")
                _ensure_workspace_dirs(path)
                return path

            if base_root is None:
                raise ValueError("未配置工作区根目录 workspace_dir")
            path = (base_root / conversation_id / "workspace").resolve()
            if not path.is_relative_to(base_root) or path == base_root:
                raise PermissionError("会话工作区路径越界")
            _ensure_workspace_dirs(path)
            await self.create_workspace(conversation_id, str(path))
            return path

    async def remove_workspace(self, conversation_id: str) -> bool:
        """安全删除指定会话的工作区目录与数据库记录；仅允许删除根目录下的会话目录。"""
        if not conversation_id or not conversation_id.strip():
            return False
        async with self._lock:
            existing = await self.query_workspace(conversation_id)
            if not isinstance(existing, dict):
                return False
            target = Path(existing["workspace_path"]).resolve()
            if self.workspace_root is not None and (
                not target.is_relative_to(self.workspace_root)
                or target == self.workspace_root
            ):
                logger.warning(
                    "Skip deleting workspace outside root: conv=%s path=%s",
                    conversation_id,
                    target,
                )
                return False

            _remove_path(target)
            # 若父目录 <workspace_root>/<conversation_id> 已为空，顺带清理空目录。
            parent = target.parent
            if (
                self.workspace_root is not None
                and parent != self.workspace_root
                and parent.is_relative_to(self.workspace_root)
                and parent.is_dir()
            ):
                try:
                    parent.rmdir()
                except OSError:
                    pass

            await self.delete_workspace(conversation_id)
            return True

    async def query_workspace(
        self, conversation_id: str | None
    ) -> list[WorkSpace_QueryResult] | WorkSpace_QueryResult | None:
        if conversation_id:
            result = await self.workspace_repo.query_workspaces(conversation_id)
        else:
            result = await self.workspace_repo.query_workspaces(None)
        if result is not None:
            if isinstance(result, list):
                return [self.convert(row) for row in result]
            return self.convert(result)
        return None

    @staticmethod
    def convert(row: WorkSpaceQuery) -> WorkSpace_QueryResult:
        return WorkSpace_QueryResult(
            conversation_id=row.conversation_id,
            workspace_name=Path(row.file_path).name,
            workspace_path=row.file_path,
        )


def _ensure_workspace_dirs(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    (target / "log").mkdir(parents=True, exist_ok=True)


def _remove_path(target: Path) -> None:
    if not target.exists() and not target.is_symlink():
        return
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)


