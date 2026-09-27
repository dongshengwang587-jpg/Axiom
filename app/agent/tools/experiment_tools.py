from __future__ import annotations

from app.agent.context import RunContext
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext

class CreateExperimentTool(Tool):
    permission = "control"

    name = "create_experiment"

    description = "创建新实验，用户需提供实验的名字、使用的数据集以及实验配置，若用户未提供，就先读取项目，获取这些信息"

    parameters = {
        "type": "object",
        "properties": {
            "name": {"type": "string",
            "description":"实验的名字"},
            "experiment_config":
            {"type": "string",
            "description":"实验采用的配置，比如模型是什么，数据集是什么，学习率设置多少，种子是多少等"}
        },
        "required": ["name","experiment_config"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs):
        name = kwargs["name"]
        experiment_config = kwargs["experiment_config"]
        experiment_dto = await ctx.experiment_query.create_experiment({
            "name": name,
            "config": experiment_config
        })
        if experiment_dto is None:
            return None
        else:
            return experiment_dto


class ListExperimentsTool(Tool):
    name = "list_experiments"
    description = "列出所有的模型训练实验。用户未提供实验名字或实验ID时应先调用此工具。"
    parameters = {
        "type": "object",
        "properties": {
            "status": {
                "type": ["string", "null"],
                "description": "可选状态，如 running、completed、failed",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
        },
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, status: str | None = None, limit: int = 20,**kwargs) -> dict:
        return await ctx.experiment_query.list_experiments(status=status, limit=limit)


class GetTrainingStatusTool(Tool):
    name = "get_training_status"
    description = "查询一个实验的运行状态、配置和最新训练指标。"
    parameters = {
        "type": "object",
        "properties": {"experiment_id": {"type": "string"}},
        "required": ["experiment_id"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs) -> dict:
        experiment_id = kwargs["experiment_id"]

        status = await ctx.experiment_query.query_experiments_status(experiment_id=experiment_id)

        return {
                "实验状态为":status
            }



def get_experiment_tools() -> list[Tool]:
    return [
        CreateExperimentTool(),
        ListExperimentsTool(),
        GetTrainingStatusTool(),
    ]
