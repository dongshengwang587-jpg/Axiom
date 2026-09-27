"""修复任务生成器"""
import logging
from typing import Any


from app.agent.llm.reponse_format_repair import ResponseFormatRepairError, ResponseFormatRepairer
from app.agent.context.context import FixTaskContextRequest
from app.agent.context.base import ContextBuilder
from app.agent.llm.core import AgentExecutor
from app.agent.tools.tool_section import ToolSection

logger = logging.getLogger(__name__)


class FixGenerator:
    def __init__(self, executor:AgentExecutor, tool_selection:ToolSection, response_format_repair:ResponseFormatRepairer, context:ContextBuilder[FixTaskContextRequest],max_iterations:int):
        self.executor = executor
        self.tool_selection = tool_selection
        self.response_format_repair = response_format_repair
        self.context = context
        self.max_iterations = max_iterations


    async def generate(self,prompt:str, request:FixTaskContextRequest, response_format:dict[str,Any], response_schema:dict[str,Any], conversation_id:str) -> dict[str, Any]:
        data:dict[str, Any] = {}
        # 1.构建上下文
        context = await self.context.build_context(prompt=prompt, request=request)
        # 2.获取工具
        tools = self.tool_selection.tool_select("repair_task_tools_names")
        # 3.发起请求
        logger.info("fix_generator_runing")
        response = await self.executor.execute(context,tools, self.max_iterations, conversation_id, response_format, run_context=None)
        # 4. 验证结果是否符合提示词规则
        data = await self.response_format_repair.repair(response_schema, response)
        # 5.修复任务
        return data
    

