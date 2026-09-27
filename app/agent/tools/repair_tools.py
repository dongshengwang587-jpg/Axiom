from typing import Any

from app.agent.context import RunContext
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext


class Repair_ManagerTool(Tool):
    def execution_error(self, data: Any) -> str | None:
        outcome = data.get("status") if isinstance(data, dict) else None
        if isinstance(outcome, dict):
            if outcome.get("status") in {"blocked", "retry"}:
                return str(outcome.get("reason") or "修复流程未完成")
            result = outcome.get("repair_result")
            if isinstance(result, dict) and result.get("executor_status") == "executor_failed":
                return str(result.get("executor_reason") or "修复执行失败")
        return super().execution_error(data)
    permission = "control"

    def approval_summary(self, arguments: dict[str, Any]) -> str:
        return "启动任务修复流程。此批准仅允许开始分析；其中的写文件、命令执行等控制操作仍需逐项批准。"

    name = "repair_manager_tool"
    
    description = """
    修复已经实际执行失败，或经验证未达到目标的任务。

    根据原任务、原目标、执行环境及系统提供的真实执行记录，
    分析失败原因，生成并执行必要的修复任务，并验证修复目标。

    适用场景：
    - 工具执行结果明确表明原任务执行失败。
    - 原任务操作已完成，但验证结果表明预期目标尚未实现。

    调用要求：
    - failed_task 应描述原来的失败任务，不要把未经验证的原因或猜测的修复方案当作事实。
    - failed_task_goal 应保留原任务的目标和验收标准。
    - executor_env 只填写输入或工具结果已经确认的环境信息；
      尚未确认的信息应明确标为未知。
    - 修复必须遵守原任务允许的修改范围，不得降低验收标准、
      删除必要功能或屏蔽异常来制造成功。
    - 证据不足或无法继续修复时，应说明阻塞或失败原因。

    执行记录由系统提供，不需要通过工具参数提交。
    调用完成不等于原任务已经成功；返回 ready 时，
    应重新尝试原任务，并依据实际执行或验证结果判断是否成功。
    """.strip()

    parameters = {
        "type": "object",
        "properties": {
            "failed_task": {
                "type": "string",
                "minLength": 1,
                "pattern": r"\S",
                "description": (
                    "已经执行失败或未达到目标的原任务。"
                    "说明原本要执行的操作、操作对象，以及已明确的修改范围。"
                    "应描述原任务，不要直接填写猜测的修复方案。"
                ),
            },
            "failed_task_goal": {
                "type": "string",
                "minLength": 1,
                "pattern": r"\S",
                "description": (
                    "原任务应达到的目标及可验证的验收标准。"
                    "例如：使用原任务对应的 Python 解释器成功导入 torch，"
                    "验证进程退出码为 0。"
                    "不得为了方便修复而降低或替换原目标。"
                ),
            },
            "executor_env": {
                "type": "string",
                "minLength": 1,
                "pattern": r"\S",
                "description": (
                    "原任务实际执行环境的已知信息。"
                    "根据任务需要说明工作目录、Python 解释器、虚拟环境、"
                    "操作系统、容器及相关配置。"
                    "路径和环境信息必须来自输入或实际工具结果；"
                    "缺失的信息明确标为未知，不得推测补全。"
                ),
            },
        },
        "required": [
            "failed_task",
            "failed_task_goal",
            "executor_env",
        ],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context: RunContext, **kwargs: Any):
        conversation_id = kwargs["conversation_id"]
        factory = ctx.repair_orchestrator_factory
        if factory is None:
            raise RuntimeError("未配置修复管理器工厂")

        orchestrator = factory()

        status = await orchestrator.run(
            failed_task=kwargs["failed_task"],
            failed_task_goal=kwargs["failed_task_goal"],
            executor_env=kwargs["executor_env"],
            executor_record=[list(run_context.records)],
            conversation_id=conversation_id,
        )

        return {"status": status}


def repair_manager_tool() -> list[Tool]:
    return [
        Repair_ManagerTool(),
    ]
