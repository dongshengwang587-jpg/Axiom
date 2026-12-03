import logging

import asyncio

from app.agent.context import RunContext
from app.agent.llm.provider import MessageBuilder
from app.agent.tools.tool_registry import ToolRegistry

logger = logging.getLogger(__name__)


class Action:
    def __init__(self,registry:ToolRegistry, provider:MessageBuilder):
        self.registry = registry
        self.provider: MessageBuilder = provider

    async def run(self, tool_calls, run_context:RunContext, *, conversation_id: str,
                  allowed_tools: set[str] | None = None) -> dict[str,list[str]]:
        tool_ids:list[str] = []
        tool_results:list[str] = []
        for tool_call in tool_calls:
            # 1.执行工具
            result = await self.registry.execute(
                tool_call.name, tool_call.arguments, run_context=run_context,
                conversation_id=conversation_id, tool_call_id=tool_call.id, allowed_tools=allowed_tools,
            )
            # 2.更新运行上下文
            run_context.update_records(tool_call.name, tool_call.arguments, {
                    "output": result.output,
                    "duration_ms": result.duration_ms
            })
            i = 0
            for i in range(2):
                if not result.output["success"]:
                    # 3.再次执行工具
                    await asyncio.sleep(1)
                    result = await self.registry.execute(
                    tool_call.name, tool_call.arguments, run_context=run_context,
                    conversation_id=conversation_id, tool_call_id=tool_call.id, allowed_tools=allowed_tools,
                    )
                else:
                    break
            # 4.记录工具 id 与工具运行结果
            tool_ids.append(tool_call.id)
            tool_results.append(str(result))
            if i>=2:
                return {
                    "tool_ids": tool_ids,
                    "tool_results": tool_results
                }
        return {
            "tool_ids": tool_ids,
            "tool_results": tool_results
        }
