from typing import Any

from app.agent.context import RunContext
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext


SUBAGENT_NAME = {
    "experiment_start_agent","monitor_agent","analysis_agent"
}

class SubAgentTool(Tool):

    name = "SubAgentTool"

    description = f"创建完成某一类任务的智能体，比如实验启动智能体、实验训练情况智能检测智能体、实验训练结果汇总分析智能体，调用此工具时注意给要创建的智能体名字，目前可以创建的智能体名字包括{SUBAGENT_NAME}"

    parameters = {
        "type": "object",
        "properties": {
            "subagent_name":
                {"type": "string",
                "description":"智能体的名字"},
            "task_content":
                {"type": "string",
                "description":"给与此智能体要完成的任务的内容"},
            "required": ["subagent_name", "task_content"],
            "additionalProperties": False,
        }
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        subagent_name = kwargs.get("subagent_name")
        if subagent_name and subagent_name in SUBAGENT_NAME:
            # 创建子智能体
            pass
            return {"子智能体创建成功，且开始去执行交付的任务"}
        else:
            raise ValueError("子智能体名字不在能被创建的列表中")



