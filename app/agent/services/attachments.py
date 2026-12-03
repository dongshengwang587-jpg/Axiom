"""接收浏览器文件流；附件保存在会话工作区内，不自动解压或执行。"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

import aiofiles

from app.agent.repositories.attachment import AttachmentRepo
from app.agent.services.conversation import ConversationService
from app.agent.services.workspace import WorkSpaceService

logger = logging.getLogger(__name__)
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
MAX_MESSAGE_ATTACHMENTS = 10


class AttachmentError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class UploadStream(Protocol):
    filename: str | None
    size: int | None

    async def read(self, size: int = -1) -> bytes: ...


class AttachmentService:
    def __init__(
        self,
        attachments: AttachmentRepo,
        workspaces: WorkSpaceService,
        conversations: ConversationService,
        workspace_root: str | Path,
        *,
        max_bytes: int = MAX_ATTACHMENT_BYTES,
    ) -> None:
        self.attachments = attachments
        self.workspaces = workspaces
        self.conversations = conversations
        self.workspace_root = Path(workspace_root).resolve()
        self.max_bytes = max_bytes
        self._workspace_lock = asyncio.Lock()

    @staticmethod
    def validate_filename(filename: str | None) -> str:
        if not filename or not filename.strip() or len(filename) > 180:
            raise AttachmentError("文件名为空或过长（最多 180 个字符）")
        if any(ord(char) < 32 or char in '<>:"/\\|?*' for char in filename):
            raise AttachmentError("文件名不能包含路径或特殊字符")
        stem = filename.split(".")[0].rstrip(" ").upper()
        reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
        reserved.update(f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "123456789¹²³")
        if filename.endswith((".", " ")) or stem in reserved:
            raise AttachmentError("文件名不受服务器支持，请重命名后上传")
        return filename

    async def _workspace(self, conversation_id: str) -> Path:
        async with self._workspace_lock:
            existing = await self.workspaces.query_workspace(conversation_id)
            if existing is not None:
                if isinstance(existing, list) or existing["conversation_id"] != conversation_id:
                    raise AttachmentError("会话工作区信息不一致", 409)
                path = Path(existing["workspace_path"]).resolve()
            else:
                path = (self.workspace_root / conversation_id / "workspace").resolve()
            if not path.is_relative_to(self.workspace_root) or path == self.workspace_root:
                raise AttachmentError("会话工作区不在允许的目录中", 403)
            path.mkdir(parents=True, exist_ok=True)
            if existing is None:
                await self.workspaces.create_workspace(conversation_id, str(path))
            return path

    async def upload(self, conversation_id: str, upload: UploadStream) -> dict[str, Any]:
        await self.conversations.get_or_create(conversation_id, "")
        filename = self.validate_filename(upload.filename)
        if upload.size is not None and upload.size > self.max_bytes:
            raise AttachmentError("单个文件不能超过 50 MB", 413)
        workspace = await self._workspace(conversation_id)
        folder = (workspace / "uploads" / uuid4().hex).resolve()
        if not folder.is_relative_to(workspace):
            raise AttachmentError("上传目录不在当前工作区内", 403)
        folder.mkdir(parents=True, exist_ok=False)
        target = folder / filename
        temporary = folder / (filename + ".part")
        size = 0
        try:
            async with aiofiles.open(temporary, "xb") as output:
                while chunk := await upload.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise AttachmentError("单个文件不能超过 50 MB", 413)
                    await output.write(chunk)

            # 持久化期间不取消事务；调用方取消时先等待事务结束，避免删掉已提交的文件。
            commit = asyncio.create_task(self._commit(conversation_id, filename, temporary, target, size))
            try:
                return await asyncio.shield(commit)
            except asyncio.CancelledError:
                try:
                    await commit
                except Exception:
                    logger.exception("附件持久化未完成")
                raise
        finally:
            temporary.unlink(missing_ok=True)
            # 只移除本次创建且为空的目录，不删除已成功上传的文件。
            try:
                folder.rmdir()
            except OSError:
                pass

    async def _commit(
        self, conversation_id: str, filename: str, temporary: Path, target: Path, size: int,
    ) -> dict[str, Any]:
        temporary.replace(target)
        try:
            attachment_id = await self.attachments.create_attachment(
                conversation_id, filename, str(target), "ready", size,
            )
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return {"id": attachment_id, "original_name": filename, "size_bytes": size,
                "storage_path": str(target), "upload_status": "ready"}

    async def resolve(self, conversation_id: str, attachment_ids: list[str]) -> list[dict[str, Any]]:
        if len(attachment_ids) > MAX_MESSAGE_ATTACHMENTS or len(set(attachment_ids)) != len(attachment_ids):
            raise AttachmentError("每条消息最多 10 个附件，且不能重复")
        result = []
        workspace_info = await self.workspaces.query_workspace(conversation_id)
        if not isinstance(workspace_info, dict):
            raise AttachmentError("当前会话没有工作区", 409)
        workspace = Path(workspace_info["workspace_path"]).resolve()
        for attachment_id in attachment_ids:
            records = await self.attachments.get_attachment(attachment_id)
            if not records or records[0].conversation_id != conversation_id:
                raise AttachmentError("附件不存在或不属于当前会话", 404)
            record = records[0]
            if record.message_id not in (None, "None", ""):
                raise AttachmentError("附件已关联其他消息，请重新上传", 409)
            path = Path(record.storage_path).resolve()
            if (record.upload_status != "ready" or not path.is_file()
                    or not path.is_relative_to(workspace)
                    or not path.is_relative_to(self.workspace_root)):
                raise AttachmentError("附件尚未就绪或已不可用，请重新上传", 409)
            result.append({"id": record.id, "original_name": record.original_name,
                           "storage_path": str(path), "size_bytes": record.size_bytes,
                           "upload_status": "ready"})
        return result
