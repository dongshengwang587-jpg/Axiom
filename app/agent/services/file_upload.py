from __future__ import annotations

import logging
import shutil
import zipfile
from pathlib import Path

from app.agent.repositories.attachment import AttachmentRepo

logger = logging.getLogger(__name__)

ALLOWED_SUFFIXES: frozenset[str] = frozenset({
    ".py",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".csv",
    ".zip",
    ".pdf"
})

class UploadFileService:

    def __init__(self,attachment:AttachmentRepo):
        self.attachment = attachment

    async def upload_file(self,conversation_id, source_path:str, storage_path:str)->str:

        attach_id: str | None = None

        try:
            # 验证文件路径
            self._validate_source(source_path=source_path)

            # 保存文件上传记录
            attach_id = await self.attachment.create_attachment(conversation_id=conversation_id,
                                                    original_name=Path(source_path).name, storage_path=storage_path,
                                                    upload_status="uploading",size_bytes=202)
            # 获取文件
            file_path = Path(source_path).resolve()
            is_zip = self.is_zip_file(file_path)
            target_dir = Path(storage_path)
            target_dir.mkdir(parents=True, exist_ok=True)

            copied_path = await self.copy_file(
                file_path,
                target_dir / file_path.name,
            )

            if not is_zip:
                await self.mark_ready(attach_id)
                return attach_id

            with zipfile.ZipFile(copied_path, "r") as archive:
                members = archive.infolist()

                # 解压之前，检查所有成员的目标路径。
                for member in members:
                    output_path = (target_dir / member.filename).resolve()

                    if not output_path.is_relative_to(target_dir):
                        raise ValueError(
                            f"压缩包包含越界路径：{member.filename}"
                        )

                    if output_path == copied_path:
                        raise ValueError(
                            f"解压文件与压缩包同名：{member.filename}"
                        )

                archive.extractall(target_dir)

            # 只有完整解压成功并关闭压缩包后，才删除复制的压缩包。
            copied_path.unlink()
            await self.mark_ready(attach_id)
            return attach_id
        except Exception as exc:
            if attach_id is not None:
                try:
                    await self.mark_failed(attach_id)
                except Exception as e:
                    logger.exception(
                        "更新上传失败状态失败，attach_id=%s", attach_id
                    )
            raise

    async def mark_ready(self,attach_id: str):
        await self.attachment.mark_ready(attach_id)

    async def mark_failed(self,attach_id: str):
        await self.attachment.mark_failed(attach_id)

    async def query_status(self, attach_id: str) -> str:
        query = await self.attachment.get_attachment(attach_id)
        if not query:
            raise ValueError(f"上传记录不存在：{attach_id}")
        return query[0].upload_status

    async def upload_path(self,attach_id: str) -> str:
        query = await self.attachment.get_attachment(attach_id)
        store_path = query[0].storage_path
        return store_path


    def _validate_source(self, source_path:str | None)-> None:
        # 1.判断路径是否为空
        try:
            path = self.parse_source_path(source_path)
        except ValueError as e:
            logger.info(e)
            raise ValueError(e)


        # 2.检验文件是否存在
        if not path.exists():
            logger.info("文件不存在")
            raise ValueError("文件路径不存在")

        # 3.判断文件是否是可传的文件类型
        try:
            self.validate_file_type(path)
        except ValueError as e:
            logger.info(e)
            raise ValueError(e)

        # 4.判断文件是否可读取
        try:
            self.validate_readable(path)
        except ValueError as e:
            logger.info(e)
            raise ValueError(e)

    @staticmethod
    async def copy_file(source_path: Path, final_path: Path) -> Path:
        """复制到临时文件，完成后重命名为正式文件。"""
        final_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = final_path.with_name(final_path.name + ".part")

        # 目标目录应使用独立的 attachment_id，避免上传之间发生冲突。
        if final_path.exists() or temp_path.exists():
            raise FileExistsError(f"目标文件或临时文件已存在：{final_path}")

        try:
            shutil.copyfile(source_path, temp_path)
            temp_path.rename(final_path)
        except OSError:
            temp_path.unlink(missing_ok=True)
            raise

        return final_path

    @staticmethod
    def is_zip_file(source_path: Path) -> bool:
        if not source_path.is_file():
            raise ValueError(f"路径不存在或不是普通文件：{source_path}")

        return zipfile.is_zipfile(source_path)

    @staticmethod
    def parse_source_path(raw_path: str | None) -> Path:
        if raw_path is None or not raw_path.strip():
            raise ValueError("请选择文件或输入文件路径")

        return Path(raw_path)

    @staticmethod
    def validate_file_type(source_path: Path) -> None:
        # 获取文件的最后一个扩展名，并转换成小写
        suffix = source_path.suffix.lower()

        if suffix not in ALLOWED_SUFFIXES:
            # sorted(ALLOWED_SUFFIXES)，将允许的扩展名集合排序
            allowed = ", ".join(sorted(ALLOWED_SUFFIXES))
            # ValueError：参数值异常
            # suffix or '无扩展名'：代表前面存在就返回前面的，否则返回后面的
            raise ValueError(
                f"不支持文件类型：{suffix or '无扩展名'}；"
                f"允许的类型：{allowed}"
            )
    @staticmethod
    def validate_readable(source_path: Path) -> None:
        try:
            with source_path.open("rb") as file:
                file.read(1)
        except PermissionError as exc:
            raise PermissionError(
                f"没有权限读取文件：{source_path}"
            ) from exc
        except OSError as exc:
            raise OSError(
                f"无法读取文件：{source_path}，原因：{exc}"
            ) from exc