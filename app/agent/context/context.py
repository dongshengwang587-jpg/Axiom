from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, TypeAlias
from uuid import uuid4

from app.agent.memory.memory import MemoryService
from app.agent.context.base import ContextBuilder,Messages
from app.agent.llm.provider import MessageBuilder
from app.agent.llm.types import ToolCall
from app.agent.domain.execution import ExecutionOrigin, current_origin

logger = logging.getLogger(__name__)

_SHORT_QUERY_THRESHOLD = 18
_DEICTIC_MARKERS = (
    "这", "那", "上次", "刚才", "继续", "下一步", "它", "前面", "上面", "该", "原方案", "这个", "那个",
)
_DEFAULT_RETRIEVAL_K = 6
_DEFAULT_MIN_VECTOR_SCORE = 0.35
_DEFAULT_MAX_PER_CATEGORY = 2


def _build_retrieval_query(
    question: str,
    recent_messages: list[dict[str, Any]],
) -> tuple[str, str]:
    """对短句或含指代的提问拼接最近用户消息，避免额外调用 LLM。"""
    cleaned = question.strip()
    if not cleaned:
        return question, question

    needs_context = (
        len(cleaned) < _SHORT_QUERY_THRESHOLD
        or any(marker in cleaned for marker in _DEICTIC_MARKERS)
    )
    if not needs_context or not recent_messages:
        return cleaned, cleaned

    prev_user_texts: list[str] = []
    for msg in reversed(recent_messages):
        if msg.get("role") != "user":
            continue
        content = str(msg.get("content") or "").strip()
        if not content or content == cleaned:
            continue
        prev_user_texts.append(content)
        if len(prev_user_texts) >= 2:
            break

    if not prev_user_texts:
        return cleaned, cleaned

    prev_user_texts.reverse()
    vector_query = "\n".join([*prev_user_texts, cleaned])
    keyword_query = f"{prev_user_texts[-1]} {cleaned}"
    return vector_query, keyword_query


def _merge_and_group_memories(
    pinned: list[dict[str, Any]],
    retrieved: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """按记忆 ID 去重（必载约束优先），并按 memory_type 分组。"""
    grouped: dict[str, list[dict[str, Any]]] = {}
    seen_ids: set[str] = set()

    for item in [*pinned, *retrieved]:
        memory_id = str(item.get("id") or "")
        content = str(item.get("user_message") or "").strip()
        if not content:
            continue
        if memory_id and memory_id in seen_ids:
            continue
        if memory_id:
            seen_ids.add(memory_id)

        category = str(item.get("memory_type") or "other")
        entry: dict[str, Any] = {
            "id": memory_id,
            "content": content,
            "source": item.get("source", "retrieved"),
        }
        if item.get("updated_at"):
            entry["updated_at"] = item["updated_at"]
        grouped.setdefault(category, []).append(entry)

    return grouped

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
        # 2.无 LLM 规则扩写短句/指代查询，再执行 broad 混合检索与必载记忆加载
        question = request.question
        vector_query, keyword_query = _build_retrieval_query(question, recent_messages)
        retrieved_memories = await self.query_memories(
            vector_query,
            keyword_query,
            k=_DEFAULT_RETRIEVAL_K,
            conversation_id=conversation_id,
        )
        pinned_memories = await self.query_pinned_memories(conversation_id=conversation_id)
        grouped_memories = _merge_and_group_memories(pinned_memories, retrieved_memories)
        # 3.组装最近会话与分组后的相关长期记忆
        user_content = {
            "主任务": question,
            "最近对话": recent_messages,
            "与问题相关的记忆": grouped_memories,
        }
        # 4.构建上下文
        context = self.provider.build_initial_messages(
            prompt,
            json.dumps(user_content, ensure_ascii=False),
        )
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

    async def query_pinned_memories(
        self,
        *,
        conversation_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """加载当前会话下需固定携带的核心约束与科研画像记忆。"""
        list_pinned = getattr(self.memory_service, "list_pinned_memories", None)
        if not callable(list_pinned):
            return []
        try:
            return await list_pinned(conversation_id=conversation_id)
        except Exception:
            logger.exception("Failed to query pinned memories")
            return []

    async def query_memories(
        self,
        question: str,
        keyword: str,
        k: int = _DEFAULT_RETRIEVAL_K,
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
                min_vector_score=_DEFAULT_MIN_VECTOR_SCORE,
                max_per_category=_DEFAULT_MAX_PER_CATEGORY,
                enable_recency_boost=True,
            )
            logger.info(results)
            memories = [
                {
                    "user_message": m["user_message"],
                    "memory_type": m.get("memory_type") or "other",
                    "score": m["score"],
                    "source": m.get("source", "retrieved"),
                    "id": m["id"],
                    "updated_at": m.get("updated_at"),
                }
                for m in results
                if m.get("user_message")
            ]
            return memories
        except Exception:
            return []


class RunContext:
    def __init__(
            self,
            *,
            origin: ExecutionOrigin | None = None,
    ):
        self.run_id: str = uuid4().hex
        self.origin = origin if origin is not None else current_origin.get()
        self.records: list[dict[str, Any]] = []

    def update_records(self, tool_name:str, arguments:dict[str, Any], result:dict[str,Any]) -> None:
        """更新运行上下文的执行记录"""
        record = self._to_record(tool_name, arguments, result)
        self.records.append(record)

    def _to_record(self, tool_name:str, arguments:dict[str, Any], result:dict[str,Any]):
        """转换成记录，记录形式可在此改变"""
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
