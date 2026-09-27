from dataclasses import dataclass
import logging
from typing import Any

from app.agent.context.context import ReactContextUpdater,RunContext,ActionContextRequest, ReasonerContextRequest
from app.agent.react.action import Action
from app.agent.react.reasoner import Reasoner
from app.agent.context.base import Messages

logger = logging.getLogger(__name__)


@dataclass
class AgentExecutor:
    reasoner: Reasoner
    action: Action
    context: ReactContextUpdater


    async def execute(self,context:Messages, tools:list[dict[str,Any]], max_iterations: int, conversation_id:str,response_format:dict[str,Any],*, run_context:RunContext | None,):

        if run_context is None:
            run_context = RunContext(False)

        if max_iterations <= 0:
            raise ValueError("max_iterations must be > 0")

        allowed_tools = {tool.get("function", tool)["name"] for tool in tools}

        for _ in range(max_iterations):
            # 1.执行大模型思考
            response = await self.reasoner.run(context=context, tools=tools, response_format=response_format)

            logger.info(response)

            # 2.更新上下文
            context = await self.context.update_context(context,request=ReasonerContextRequest(
                content=str(response.content),
                tool_calls=response.tool_calls,
                reasoning_content=response.reasoning_content,
            ))
            # 3.判断是否需要调用工具
            if response.tool_calls:
                logger.info(response.tool_calls)
                # 4.调用工具
                content = await self.action.run(response.tool_calls, run_context=run_context,
                                                conversation_id=conversation_id, allowed_tools=allowed_tools)
                # 5.更新工具调用后的上下文
                context = await self.context.update_context(context,request=ActionContextRequest(
                    tool_ids=content["tool_ids"],
                    tool_results=content["tool_results"],
                ))
            else:
                # 6.无工具调用则，直接返回结果
                logger.info(response.content)
                return response.content

        raise RuntimeError("已达到最大任务处理轮数，仍未获得最终回答")


