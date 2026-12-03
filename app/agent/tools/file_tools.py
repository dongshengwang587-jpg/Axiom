from __future__ import annotations

import asyncio

from pathlib import Path
from typing import Any

from app.agent.context import RunContext
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext

TEXT_SUFFIXES = {
      ".py", ".md", ".txt", ".json", ".jsonl",
      ".yaml", ".yml", ".toml", ".ini", ".cfg",
      ".sh", ".bat", ".ps1",
  }

async def _workspace_root(ctx: ToolContext, conversation_id:str) -> Path:
    if not conversation_id:
        raise ValueError("缺少当前会话 ID，无法访问工作区文件")
    workspace = await ctx.workspace_service.query_workspace(conversation_id)
    if workspace is None:
        raise ValueError("当前会话尚未创建工作区")
    if workspace["conversation_id"] != conversation_id:
        raise PermissionError("工作区不属于当前会话")
    root = Path(workspace["workspace_path"]).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"工作区目录不存在或无效：{root}")
    return root


def _resolve_target(root: Path, file_address: str, parameter: str) -> Path:
    if not isinstance(file_address, str) or not file_address.strip():
        raise ValueError(f"{parameter} 必须是非空字符串")

    target = Path(file_address)

    if not target.is_absolute():
        target = root / target
    else:
        target = target

    root = root.resolve()
    target = target.resolve()

    if not target.is_relative_to(root):
        raise PermissionError(f"{parameter} 必须位于当前会话工作区内")

    return target


def _read_text(root: Path, file_address: Any) -> str | dict[str, str]:
    files: dict[str, str] = {}
    errors: dict[str, str] = {}
    target = _resolve_target(root, file_address, "file_address")
    if not target.exists():
        raise FileNotFoundError(f"File not found: {file_address}")
    if target.is_dir():
        for item in target.rglob("*"):
            if not item.is_file():
                continue
            relative_path = item.relative_to(root).as_posix()
            try:
                files[relative_path] = _read_text_with_encoding(item)
            except (OSError, ValueError) as exc:
                errors[relative_path] = str(exc)
        return files
    if not target.is_file():
        raise ValueError(f"不支持读取此类型的文件：{file_address}")
    return _read_text_with_encoding(target)


def _append_text(root: Path, file_address: Any, content: str) -> str:
    target = _resolve_target(root, file_address, "file_address")
    if target.is_dir():
        raise IsADirectoryError(f"Not a file: {file_address}")
    if target.exists() and not target.is_file():
        raise ValueError(f"不支持写入此类型的文件：{file_address}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as file:
        written = file.write(content)
    return f"已追加 {written} 个字符到 {target.relative_to(root).as_posix()}"


def _read_text_with_encoding(path: Path) -> str:
    data = path.read_bytes()

    # UTF-32 LE 的 BOM 也以 FF FE 开头，需先排除。
    import codecs
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ValueError(f"暂不支持 UTF-32 编码：{path}")

    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"

    try:
        return data.decode(encoding, errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"文件解码失败：{path}，尝试编码：{encoding}，"
            f"错误字节位置：{exc.start}。请检查文件编码或是否为二进制文件。"
        ) from exc


class Read_File_tool(Tool):
    name = "Read_file"

    description = (
        "读取当前会话工作区内的文本文件；传入目录时递归读取目录内文件。"
        "支持 UTF-8（有无 BOM 均可）以及带 BOM 的 UTF-16。"
        "注意：调用阅读工具前，先判定所读文件地址是否在本会话工作区内，不在本会话工作区，不可调用此工具"
    )
    parameters = {
        "type": "object",
        "properties": {
            "file_address": {
                "type": "string",
                "description": "文件的相对路径或绝对路径",
            },
        },
        "required": ["file_address"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        conversation_id = kwargs["conversation_id"]
        root = await _workspace_root(ctx,conversation_id)
        content = await asyncio.to_thread(_read_text, root, kwargs.get("file_address"))
        return content



class Write_File_tool(Tool):

    name = "write_file"

    permission = "control"

    description = ("向当前会话工作区内的 UTF-8 文件追加内容；文件或父目录不存在时创建。"
                   "注意：调用写文件工具前，先判定所写内容文地址是否在本会话工作区内，不在本会话工作区，不可调用此工具")

    parameters = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "将要追加到文件的内容。"},
            "file_address": {
                "type": "string",
                "description": "工作区内的文件路径；相对路径基于当前会话工作区，也接受区内绝对路径。",
            },
        },
        "required": ["content", "file_address"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        content = kwargs.get("content")
        conversation_id = kwargs["conversation_id"]
        if not isinstance(content, str):
            raise ValueError("content 必须是字符串")
        root = await _workspace_root(ctx,conversation_id)
        append_content = await asyncio.to_thread(_append_text, root, kwargs.get("file_address"), content)
        return f"{append_content}写入成功"

class Upload_File_tool(Tool):
    
    permission = "control"

    name = "Upload_file"

    description = "上传文件，若上传的文件为单个文件就直接上传到工作区，若是压缩文件就先解压缩，然后上传到工作区"

    parameters = {
        "type": "object",
        "properties": {
            "file_address": {
                "type": "string",
                "description": "要被复制的文件所在的路径",
            },
        },
        "required": ["file_address"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        conversation_id = kwargs["conversation_id"]
        root = await _workspace_root(ctx,conversation_id)
        # 原文件目录地址
        file_address = kwargs["file_address"]
        try:
            attach_id = await ctx.upload_service.upload_file(conversation_id=conversation_id,source_path=file_address,storage_path=str(root))

            return f"文件上传成功，文件持久化记录ID为：{attach_id},并且添加记录状态已更新"
        except Exception as e:
            raise e

class UploadStatusQueryTool(Tool):

    name = "Upload_status_query_tool"

    description = "查询文件上传的状态"

    parameters = {
        "type": "object",
        "properties": {
            "attach_id": {
                "type": "string",
                "description": "要被查询记得上传记录ID",
            },
        },
        "required": ["attach_id"],
        "additionalProperties": False,
    }
    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        attach_id = kwargs["attach_id"]
        query_status = await ctx.upload_service.query_status(attach_id)
        if query_status == "ready":
            return "上传成功"
        else:
             return "上传失败"

class Upload_Path_Tool(Tool):
    name = "Upload_path_query"

    description = "查询脚本文件被存储的绝对路径"

    parameters = {
        "type": "object",
        "properties": {
            "attach_id": {
                "type": "string",
                "description": "要被查询记得上传记录ID",
            },
        },
        "required": ["attach_id"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        attach_id = kwargs["attach_id"]
        path = await ctx.upload_service.upload_path(attach_id)
        return f"脚本文件存储的路径为：{path}"


class GetDirectoryTreeTool(Tool):

    name = "get_directory_tree"

    description = "查询当前目录完整结构"

    metadata = {
        "name": "query_directory_tool",
    }
    parameters = {
        "type": "object",
        "properties": {
            "workspace_path": {
                "type": "string",
                "description": "会话的工作区地址"
            },
        },
        "required": ["workspace_path"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context: RunContext, **kwargs: Any):

        workspace_path = Path(kwargs["workspace_path"])

        # 获取目录结构
        directory = directory_tree(workspace_path)

        return {
            "目录结构为":directory,
        }

def directory_tree(directory: Path) -> dict:
    """返回目录结构；不展开符号链接或 Windows 目录联接。"""
    if not isinstance(directory, Path):
        raise TypeError("directory 必须是 pathlib.Path 类型")
    if not directory.exists():
        raise FileNotFoundError(f"目录不存在：{directory}")
    if not directory.is_dir():
        raise NotADirectoryError(f"路径不是目录：{directory}")

    def walk(folder: Path) -> dict:
        result = {}

        entries = sorted(
            folder.iterdir(),
            key=lambda p: (not p.is_dir(), p.name.casefold()),
        )

        for entry in entries:
            is_junction = getattr(entry, "is_junction", lambda: False)()

            if entry.is_symlink() or is_junction:
                result[entry.name] = {"__link__": str(entry.readlink())}
            elif entry.is_dir():
                result[entry.name] = walk(entry)
            else:
                result[entry.name] = None

        return result

    return walk(directory)

def file_tool() -> list[Tool]:
    return [Read_File_tool(), Write_File_tool(), Upload_File_tool(),UploadStatusQueryTool(),Upload_Path_Tool(),GetDirectoryTreeTool()]
