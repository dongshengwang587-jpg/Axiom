from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, TypeAlias, Literal
from uuid import uuid4

from app.agent.memory.memory import MemoryService
from app.agent.context.base import ContextBuilder,Messages
from app.agent.llm.provider import MessageBuilder
from app.agent.llm.types import ToolCall
from app.agent.domain.execution import ExecutionOrigin, current_origin

logger = logging.getLogger(__name__)

@dataclass(kw_only=True)
class MainTaskContextRequest:
  question: str
  conversation_id: str

@dataclass(kw_only=True)
class ReasonerContextRequest:
    content: str
    tool_calls: list[ToolCall]
    reasoning_content: str | None

@dataclass(kw_only=True)
class ActionContextRequest:
  tool_ids: list[str]
  tool_results: list[str]

REACT_CONTEXT_REQUEST: TypeAlias = (
    ReasonerContextRequest | ActionContextRequest
)

@dataclass(kw_only=True)
class Fix_Task_Generate_ContextRequest:
    failed_task: str
    failed_task_goal:str
    executor_env:str
    executor_record: list[list[dict[str,Any]]]


@dataclass(kw_only=True)
class ReplacementFixContextRequest:
    original_task: str
    original_task_failed_record: list[list[dict[str, Any]]]
    runtime_env:str

@dataclass(kw_only=True)
class Fix_Task_Executor_ContextRequest:
    fix_task: str
    fix_goal: str
    runtime_env: str


FixTaskContextRequest: TypeAlias = (
      Fix_Task_Generate_ContextRequest | ReplacementFixContextRequest | Fix_Task_Executor_ContextRequest
  )

class MainTaskContextBuilder(ContextBuilder[MainTaskContextRequest]):
    """上下文构建器"""

    def __init__(
        self,
        memory_service: MemoryService,
        provider: MessageBuilder
    ):
        self.memory_service = memory_service
        self.provider = provider

    async def build_context(self, prompt:str, *, request: MainTaskContextRequest)->Messages:
        """构建会话上下文"""
        # 1.获取最近几轮上下文会话
        conversation_id = request.conversation_id
        recent_messages = await self.recent_messages(conversation_id)
        # 2.获取与问题相关的记忆（按当前会话隔离）
        question = request.question
        memory = await self.query_memories(
            question,
            question,
            conversation_id=conversation_id,
        )
        # 3.组装最近会话与相关记忆
        user_content = {
            "主任务":question,
            "与问题相关的记忆":memory,
        }
        # 4.构建上下文
        context = self.provider.build_initial_messages(prompt,json.dumps(user_content))
        return context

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

    async def query_memories(
        self,
        question: str,
        keyword: str,
        k: int = 4,
        *,
        conversation_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """从记忆服务中检索与当前会话相关的历史记忆"""
        try:
            results = await self.memory_service.retrieve(
                question,
                keyword,
                k,
                conversation_id=conversation_id,
            )
            logger.info(results)
            memories = [
                {"user_message": m["user_message"], "score": m["score"], "id": m["id"]}
                for m in results
                if m["user_message"]
            ]
            return memories
        except Exception:
            return []


class FixTskContextBuilder(ContextBuilder[FixTaskContextRequest]):
    def __init__(self, provider:MessageBuilder):
        self.provider = provider

    async def build_context(self, prompt:str, *, request:FixTaskContextRequest) -> Messages:
        """构建修复任务上下文"""
        if isinstance(request, ReplacementFixContextRequest):
            original_task = request.original_task
            original_task_failed_record = request.original_task_failed_record
            runtime_env = request.runtime_env
            user_content = {
                "原任务":original_task,
                "原任务的失败记录":original_task_failed_record,
                "原任务的执行环境":runtime_env,
            }
            context = self.provider.build_initial_messages(prompt,json.dumps(user_content))
            return context
        elif isinstance(request, Fix_Task_Generate_ContextRequest):
            failed_task = request.failed_task
            failed_task_goal = request.failed_task_goal
            executor_env = request.executor_env
            executor_record = request.executor_record
            user_content = {
                "执行失败的任务": failed_task,
                "失败的任务的目标": failed_task_goal,
                "失败任务执行环境":executor_env,
                "失败任务的执行记录":executor_record,
            }
            context = self.provider.build_initial_messages(prompt, json.dumps(user_content))
            return context
        elif isinstance(request,Fix_Task_Executor_ContextRequest):
            fix_task = request.fix_task
            fix_goal = request.fix_goal
            runtime_env = request.runtime_env
            user_content = {
                "修复任务为":fix_task,
                "修复任务目标为":fix_goal,
                "原任务执行环境":runtime_env,
            }
            context = self.provider.build_initial_messages(prompt, json.dumps(user_content))
            return context
        else:
            raise NotImplementedError("此类型上下文无法生成")


@dataclass
class RepairState:
    node_id: str
    phase: Literal["repair", "verification"] = "repair"


class RunContext:
    def __init__(
            self,
            is_repair: bool = False,
            node_id: str | None = None,
            *,
            origin: ExecutionOrigin | None = None,
    ):
        if is_repair and not node_id:
            raise ValueError("修复运行必须提供有效的 node_id")
        self.repair = RepairState(node_id) if is_repair else None
        self.run_id: str = uuid4().hex
        self.origin = origin if origin is not None else current_origin.get()
        self.records: list[dict[str, Any]] = []

    def update_records(self, tool_name:str, arguments:dict[str, Any], result:dict[str,Any]) -> None:
        """更新运行上下文的执行记录"""
        record = self._to_record(tool_name, arguments, result)
        self.records.append(record)

    def _to_record(self, tool_name:str, arguments:dict[str, Any], result:dict[str,Any]):
        """转换成记录，记录形式可在此改变"""
        if self.repair:
            return {
                "phase":self.repair.phase,
                "tool_name":tool_name,
                "arguments":arguments,
                "result":result,
            }
        else:
            return {
                "tool_name": tool_name,
                "arguments": arguments,
                "result": result,
            }


class ReactContextUpdater:
    def __init__(self, provider:MessageBuilder):
        self.provider = provider

    async def update_context(self, original_context:Messages, *, request: REACT_CONTEXT_REQUEST) -> Messages:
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
