import logging
from typing import Any


from app.agent.context import ContextBuilder, FixTaskContextRequest, RunContext
from app.agent.llm.core import AgentExecutor
from app.agent.llm.reponse_format_repair import ResponseFormatRepairer,ResponseFormatRepairError
from app.agent.tools.tool_section import ToolSection

logger = logging.getLogger(__name__)


class FixTaskExecutor:
    def __init__(self,executor:AgentExecutor, tool_selection:ToolSection, response_format_repair:ResponseFormatRepairer, context:ContextBuilder[FixTaskContextRequest],max_iterations:int) -> None:
        self.executor = executor
        self.tool_selection = tool_selection
        self.response_format_repair = response_format_repair
        self.context = context
        self.max_iterations = max_iterations


    async def execute(self, prompt:str, run_context:RunContext, request:FixTaskContextRequest,response_format:dict[str,Any], response_schema:dict[str,Any], conversation_id:str) -> dict[str, Any]:
        logger.info("fix_task_executor_runing")
        data: dict[str, Any] = {}
        # 1.生成任务执行上下文
        context = await self.context.build_context(prompt,request=request)
        # 2.构建工具
        tools = self.tool_selection.tool_select("repair_task_tools_names")
        # 3.开始执行任务
        response = await self.executor.execute(context, tools, self.max_iterations, conversation_id, response_format, run_context=run_context)
        # 4.验证执行结果
        data = await self.response_format_repair.repair(response_schema, response)
        # 5.返回任务执行结果
        return data


