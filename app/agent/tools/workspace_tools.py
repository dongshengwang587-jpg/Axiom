import logging
from pathlib import Path
from typing import Any
import shutil

from app.agent.context import RunContext
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext

logger = logging.getLogger(__name__)

illegal_characters: set[str] = {
    '<', '>', ':', '"', '/', '\\', '|', '?', '*',
}


class CreateWorkspaceTool(Tool):
    permission = "control"

    name = "create_workspace"

    description = (
        "为当前会话创建工作区目录及 log 子目录，并保存工作区与会话的关联。"
        "当前会话已有工作区时不重复创建。"
        "workspace_name 表示工作区目录名称，不是文件路径。"
    )

    metadata = {
        "name": "create_workplace_tool",
        "summary":"创建新的实验空间，划定可操作范围",
        "keywords":["创建","工作区","实验空间"],
        "example":[
            "开辟新的实验空间","创建新的实验空间"
        ],
        "requires":{
            "workspace_name":{
                "type":"string",
                "description":"实验空间的名字"
            },
        },
        "provides":{

        }
    }

    parameters = {
        "type": "object",
        "properties": {
            "workspace_name": {
                "type": "string",
                "minLength": 1,
                "pattern": r"\S",
                "description": (
                    "工作区的单级目录名称，例如 experiment_001。"
                    "不得填写绝对路径、路径分隔符或 .、..。"
                ),
            },
        },
        "required": ["workspace_name"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        # 1.查询当前会话工作区
        conversation_id = kwargs["conversation_id"]
        if not conversation_id:
            raise ValueError("缺少当前会话 ID，无法创建工作区")
        result = await ctx.workspace_service.query_workspace(conversation_id)

        # 2.判断当前会话是否有工作区
        if result is None:
            workspace_name = kwargs["workspace_name"]
            validate_workspace_name(workspace_name)
            root_dir = Path(ctx.workspace_dir)
            workplace_path = root_dir / conversation_id / workspace_name

            create_absolute_dir(workplace_path)

            await ctx.workspace_service.create_workspace(
                conversation_id=conversation_id,
                storage_path=str(workplace_path),
            )
        else:
            logger.info("当前会话已有工作区，无需再次创建")


class ListWorkspacesTool(Tool):
    name = "list_workspaces"

    description = "查询所有工作区"

    metadata = {
        "name": "query_all_workplace_tool",

    }

    parameters = {
        "type": "object",
        "properties": {},
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        result = await ctx.workspace_service.query_workspace(None)
        if result is not None:
            return [{
                "conversation_id": item["conversation_id"],
                "workspace_name": item["workspace_name"],
                "workspace_path": item["workspace_path"],
            }
            for item in result]
        return "还没有工作区被创建"


class GetCurrentWorkspaceTool(Tool):

    name = "get_current_workspace"

    description = "查询某个会话所拥有的工作区绝对地址"

    metadata = {
        "name": "get_current_workspace",
        "summary":"查询某个会话所拥有的工作区绝对地址",
        "keywords":["工作区","查询","会话"],
        "example":[
            "查询当前会话的工作区","查询工作区信息"
        ],
        "requires":{},
        "provides":{
            "workspace_path":{
                "type":"string",
                "description":"工作区所在的绝对地址"
            }
        }
    }

    parameters = {
        "type": "object",
        "properties": {},
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):

        conversation_id = kwargs["conversation_id"]

        result = await ctx.workspace_service.query_workspace(conversation_id)
        if result is not None:
            return {
                "当前会话工作区绝对地址为":result["workspace_path"],
            }
        return {
            "当前会话的工作区情况":"当前会话无工作区"
        }

class DeleteCurrentWorkspaceTool(Tool):
    permission = "control"

    name = "delete_current_workspace"

    description = "删除指定的所属本会话的工作区，其他的工作区，无删除权限"

    metadata = {
        "name": "delete_workplace_tool",
        "summary":"删除指定的所属本会话的工作区，其他的工作区，无删除权限",
        "keywords":["删除","工作区","本会话","此会话"],
        "example":["删除本会话工作区","删除会话工作区","把会话工作区删除"],
        "requires":{
            "workspace_path":{
                "type":"string",
                "description":"要被删除的工作区绝对路径"
            }
        },
        "provides":{},
        "dependencies":{
            "query_one_workplace_tool":{
                "type":"string",
                "description":"查询会话工作区绝对地址"
            }
        }
    }

    parameters = {
        "type": "object",
        "properties": {
            "workspace_path": {
                "type": "string",
                "description":"会话的工作区地址"
            },
        },
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        conversation_id = kwargs["conversation_id"]

        workspace_path = kwargs["workspace_path"]
        if not conversation_id:
            raise ValueError("缺少当前会话 ID，无法删除工作区")
        try:
            delete_path(workspace_path)
            await ctx.workspace_service.delete_workspace(conversation_id=conversation_id)
        except Exception as e:
            logger.info(e)
            raise


def validate_workspace_name(workspace_name: str) -> None:
    if workspace_name is None:
        raise ValueError("未提供工作区名字，无法创建工作区")
    for char in list(workspace_name):
        if char in illegal_characters:
            raise ValueError({"工作区名字中不得存在如下字符":illegal_characters})
        if workspace_name in {".", ".."}:
            raise ValueError({"工作区名字不得是": ".或.."})

def create_absolute_dir(target:Path):
    target.mkdir(parents=True, exist_ok=True)
    log_path = target / "log"
    log_path.mkdir(parents=True, exist_ok=True)

def delete_path(path: str | Path) -> None:
    target = Path(path)

    if not target.exists():
        return

    if target.is_file() or target.is_symlink():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)

def get_workspace_tools() -> list[Tool]:
    return [CreateWorkspaceTool(),ListWorkspacesTool(),GetCurrentWorkspaceTool(), DeleteCurrentWorkspaceTool()]
