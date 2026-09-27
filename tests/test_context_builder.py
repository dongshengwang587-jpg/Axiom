from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from app.agent.base import Messages
from app.agent.context import MainTaskContextRequest, REACT_CONTEXT_REQUEST, ActionContextRequest, ReasonerContextRequest
from llm.types import ToolCall

logger = logging.getLogger(__name__)


class MainTaskContextBuilder:
    def __init__(
            self,
            memory_service:Any,
            provider:Any,
            *,
            memory_dimension: int = 1024
            ):
        self.memory_service = memory_service
        self.provider = provider
        self.memory_dimension = memory_dimension

    async def build_context(self, prompt: str, *, request: MainTaskContextRequest) -> Messages:
        """构建会话上下文"""
        # 1.获取最近几轮上下文会话
        conversation_id = request.conversation_id
        recent_messages = await self.recent_messages(conversation_id)
        # 2.获取与与问题相关的记忆
        question = request.question
        memory = await self.query_memories(question, memory_dimension=self.memory_dimension)
        # 3.组装最近会话与相关记忆
        user_content = {
            "主任务": question,
            "最近几轮会话": recent_messages,
            "与问题相关的记忆": memory,
        }
        # 4.构建上下文
        context = self.provider.build_initial_messages(prompt, json.dumps(user_content))
        return context

    async def update_context(self, original_context: Messages, *, request: REACT_CONTEXT_REQUEST) -> Messages:
        """更新会话上下文"""
        contents: list[dict[str, Any]] = []
        if isinstance(request, ActionContextRequest):
            # 1.获取要加入上下文的内容
            tool_ids = request.tool_ids
            tool_results = request.tool_results
            if len(tool_ids) == len(tool_results):
                for tool_id, tool_result in zip(tool_ids, tool_results, strict=True):
                    content = self.provider.build_tool_result_message(
                        tool_id,
                        tool_result,
                    )
                    contents.append(content)
            else:
                raise ValueError("工具ID的个数与工具结果个数不一致")
        elif isinstance(request, ReasonerContextRequest):
            # 1.获取要加入上下文的内容
            content = request.content
            tool_calls = request.tool_calls
            reasoning_content = request.reasoning_content
            contents.append(self.provider.build_assistant_message(content, tool_calls, reasoning_content))
        else:
            raise TypeError(
                f"不支持的上下文更新请求：{type(request).__name__}"
            )
        # 2.将内容给加入原上下文
        for content in contents:
            original_context.append(content)

        return original_context

    async def recent_messages(self, conversation_id: str, limit: int = 12) -> list[dict[str, Any]]:
        """从sqlite数据库中获取最近的会话"""
        recent_messages = await self.memory_service.list_recent_messages(
            conversation_id=conversation_id, limit=limit
        )
        recent_data = [
            {"role": msg.memory_type, "content": msg.content}
            for msg in recent_messages
        ]
        return recent_data

    async def query_memories(self, question: str, memory_dimension: int, k: int = 4, keyword: str | None = None) -> \
    list[dict[str, Any]]:
        """从向量数据库中获取相关的数据"""
        try:
            results = await self.memory_service.retrieve(question, memory_dimension, keyword, k)
            logger.info(results)
            memories = [
                {"user_message": m["user_message"], "score": m["score"], "id": m["id"]}
                for m in results
                if m["user_message"]
            ]
            return memories
        except Exception:
            return []

from types import SimpleNamespace

def test_conversation_context_flow()->None:
    """测试会话提示词构建器流程"""
    asyncio.run(_test_conversation_context_flow())

async def _test_conversation_context_flow() -> None:
    # 1.模拟记忆服务，无需连接数据库
    memory_service = MagicMock()
    memory_service.list_recent_messages = AsyncMock(
        return_value=[
            SimpleNamespace(memory_type="user", content="你好"),
            SimpleNamespace(memory_type="assistant", content="有什么可以帮你？")
        ]
    )
    memory_service.retrieve = AsyncMock(
        return_value=[
            {
                "user_message":"用户正在学习python",
                "score":0.9,
                "id":"memory-1"
            }
        ]
    )
    # 2.模拟消息构建器，无需初始化模型
    provider = MagicMock()
    provider.build_initial_messages.side_effect = lambda prompt, content:[
        {"role":"system", "content":prompt},
        {"role":"assistant", "content":content}
    ]
    provider.build_assistant_message.side_effect = (
        lambda content, tool_calls, reasoning_content:{
        "role":"assistant", "content":content,
        "tool_calls":tool_calls,"reasoning_content":reasoning_content
    }
    )
    provider.build_tool_result_messages.side_effect = lambda call_id, result:{
        "role":"tool",
        "tool_call_id":call_id,
        "content":result
    }
    builder = MainTaskContextBuilder(memory_service, provider)
    # 3. 验证初始上下文
    context = await builder.build_context(
        prompt="你是一个学习助手",
        request=MainTaskContextRequest(
            question="如何学习 Python？",
            conversation_id="memory-1",
        )
    )
    # assert_awaited_once_with 含义：恰好被等待一次，且参数符合预期
    memory_service.list_recent_messages.assert_awaited_once_with(
        conversation_id="memory-1", limit=12
    )

    memory_service.retrieve.assert_awaited_once_with(
        "如何学习 Python？", 1024, None, 4
    )
    # 这个 Mock 对象是否恰好被调用了一次，不检查调用参数
    provider.build_initial_messages.assert_called_once()

    user_content = json.loads(context[1]["content"])
    assert user_content["主任务"] == "如何学习 Python？"
    assert len(user_content["最近几轮会话"]) == 2
    assert user_content["与问题相关的记忆"] == [
        {
            "user_message": "用户正在学习python",
            "score": 0.9,
            "id": "memory-1"
        }
    ]

    context = await builder.update_context(context,request=ReasonerContextRequest(
        content = "好好学习python",
        tool_calls = [ToolCall(
            id="001",
            name="read_file",
            arguments={},
        )],
        reasoning_content = "好好执行工具"
    ))

    provider.build_assistant_message.assert_called_once()



def test_fix_task_context_flow()->None:
    pass

def _test_fix_task_context_flow() -> None:
    pass