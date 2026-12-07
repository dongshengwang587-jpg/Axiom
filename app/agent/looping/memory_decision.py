"""记忆决策处理器 — 调用 LLM 判断对话是否应存入长期记忆，并产出整批决策事件。"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from jsonschema.exceptions import ValidationError

from app.agent.bus.events import MemoryCandidateSnapshot, MemoryDecisionEvent
from app.agent.context.prompts import PROMPT_DETECT
from app.agent.domain.memory_decision import MEMORY_TYPES
from app.agent.llm.provider import MessageBuilder
from app.agent.llm.response_validator import LLMResponseValidator
from app.agent.memory.memory import MemoryService

logger = logging.getLogger(__name__)

memory_decision_path = Path("D:\\Pycharm\\TrainPilot\\eval\\memory_decision_problems.json")

_RETRIEVAL_K = 20
_VALID_ACTIONS = frozenset({"Same", "NotSame", "Conflict"})
_DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string", "pattern": r"\S"},
        "memory": {"type": ["string", "null"], "pattern": r"\S"},
        "memory_type": {"type": "string", "enum": list(MEMORY_TYPES)},
        "candidate_decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "pattern": r"\S"},
                    "action": {"type": "string", "enum": sorted(_VALID_ACTIONS)},
                },
                "required": ["id", "action"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["reason", "memory", "candidate_decisions"],
    "additionalProperties": False,
    "if": {"properties": {"memory": {"type": "string"}}},
    "then": {"required": ["memory_type"]},
    "else": {"not": {"required": ["memory_type"]}},
}


class MemoryDecisionHandler:
    """调用 LLM 判断一条对话交互的长期记忆决策，构造并入队单个 MemoryDecisionEvent。

    职责边界：
    - 独立检索更大范围的候选记忆（k=20），构建带 revision 的候选快照
    - 调 LLM + 严格校验输出 + 构造整批 MemoryDecisionEvent + 一次入队
    - 不关心记忆如何落库与索引同步（由 CacheBus -> cache_handler -> MemoryService 负责）
    """

    def __init__(
        self,
        provider: MessageBuilder,
        memory_service: MemoryService | None = None,
    ) -> None:
        self._provider = provider
        self._memory_service = memory_service

    async def decide_and_apply(
        self,
        *,
        user_message: str,
        assistant_response: str,
        conversation_id: str,
        enqueue_cache: Callable[[MemoryDecisionEvent], Awaitable[Any]],
    ) -> MemoryDecisionEvent | None:
        """独立检索候选记忆、校验模型输出并整批入队一条 MemoryDecisionEvent。"""
        if self._memory_service is None:
            return None
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("conversation_id 必须是非空字符串")

        # 1. 获取最近几轮会话，有助于理解指代与背景
        conversations = await self._memory_service.list_recent_messages(conversation_id)

        # 2. 检索与当前会话相关的候选记忆及其版本快照
        message = f"user: {user_message}\nassistant: {assistant_response}\n"
        snapshots, prompt_candidates = await self._retrieve_candidates(
            message,
            conversation_id=conversation_id,
        )
        logger.debug("Memory decision candidate count: %d", len(prompt_candidates))

        # 3. 调用模型进行记忆提取与候选比对
        content = json.dumps({
                        "recent_messages": [
                            {"role": row.memory_type, "content": row.content,
                             "created_at": row.created_at}
                            for row in conversations
                        ],
                        "user_message": user_message,
                        "assistant_response": assistant_response,
                        "candidates": prompt_candidates,
                    }, ensure_ascii=False, allow_nan=False)

        llm_response = await self._provider.chat(
            messages=[
                {"role": "system", "content": PROMPT_DETECT},
                {
                    "role": "user",
                    "content": content,
                },
            ],
            tools=[],
            response_format={"type": "json_object"},
        )
        # 存储原记忆问题及模型回复
        with memory_decision_path.open("a", encoding="utf-8") as file:
            item = {
                "原记忆问题":content,
                "模型记忆决策":llm_response.content,
            }
            file.write(json.dumps(item, ensure_ascii=False, allow_nan=False))
            file.write("\n")
        # 4. 校验模型输出并构造整批事件
        try:
            event = self._parse_decision_event(
                raw_content=llm_response.content,
                conversation_id=conversation_id,
                snapshots=snapshots,
            )
        except ValueError as exc:
            logger.warning(
                "Invalid memory decision output ignored: conversation_id=%s error=%s",
                conversation_id,
                exc,
            )
            return None

        if event is None:
            return None

        # 5. 整批事件一次持久化入队
        await enqueue_cache(event)
        return event

    async def _retrieve_candidates(
        self,
        query: str,
        *,
        conversation_id: str | None = None,
    ) -> tuple[list[MemoryCandidateSnapshot], list[dict[str, Any]]]:
        if self._memory_service is None:
            return [], []
        # 查询故障不能等同于空库，否则可能在未检查旧记忆时重复新增。
        results = await self._memory_service.retrieve(
            query, query, k=_RETRIEVAL_K,
            conversation_id=conversation_id, require_available=True,
        )

        snapshots: list[MemoryCandidateSnapshot] = []
        prompt_candidates: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for item in results:
            memory_id = str(item.get("id") or "").strip()
            if not memory_id or memory_id in seen_ids:
                continue
            row = await self._memory_service.memory_repo.get_memory(memory_id)
            if row is None or row.extra.get("status") != "active":
                continue
            if conversation_id is not None and row.conversation_id != conversation_id:
                continue
            content, memory_type, revision = row.content, row.memory_type, row.revision

            seen_ids.add(memory_id)
            snapshots.append(
                MemoryCandidateSnapshot(
                    memory_id=memory_id,
                    content=content,
                    memory_type=str(memory_type),
                    revision=int(revision),
                )
            )
            prompt_candidates.append(
                {
                    "id_": memory_id,
                    "user_message": content,
                    "memory_type": str(memory_type),
                    "score": item.get("score", 0.0),
                }
            )

        return snapshots, prompt_candidates

    @staticmethod
    def _parse_decision_event(
        *,
        raw_content: str | None,
        conversation_id: str,
        snapshots: list[MemoryCandidateSnapshot],
    ) -> MemoryDecisionEvent | None:
        if not isinstance(raw_content, str) or not raw_content.strip():
            raise ValueError("模型返回内容为空")

        try:
            payload = LLMResponseValidator().validate(_DECISION_SCHEMA, raw_content)
        except ValidationError as exc:
            raise ValueError(f"模型返回不满足记忆协议：{exc.json_path}: {exc.message}") from exc

        if not isinstance(payload, dict):
            raise ValueError("模型返回顶层必须是 JSON 对象")

        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason 必须是非空字符串")

        raw_memory = payload.get("memory")
        raw_memory_type = payload.get("memory_type")

        if raw_memory is None:
            if raw_memory_type is not None:
                raise ValueError("memory 为 null 时不能指定 memory_type")
            memory_content: str | None = None
            memory_type: str | None = None
            new_memory_id: str | None = None
        else:
            if not isinstance(raw_memory, str) or not raw_memory.strip() or raw_memory.strip().lower() == "null":
                raise ValueError("memory 必须为非空字符串或 null")
            if not isinstance(raw_memory_type, str) or raw_memory_type not in MEMORY_TYPES:
                raise ValueError(f"非法的 memory_type: {raw_memory_type!r}")
            memory_content = raw_memory.strip()
            memory_type = raw_memory_type
            new_memory_id = str(uuid4())

        raw_decisions = payload.get("candidate_decisions")
        if not isinstance(raw_decisions, list):
            raise ValueError("candidate_decisions 必须是数组")

        expected_ids = {s.memory_id for s in snapshots}
        seen_ids: set[str] = set()
        same_ids: list[str] = []
        conflict_ids: list[str] = []

        for entry in raw_decisions:
            if not isinstance(entry, dict):
                raise ValueError("candidate_decisions 元素必须是对象")
            cid = entry.get("id")
            action = entry.get("action")
            if not isinstance(cid, str) or cid not in expected_ids:
                raise ValueError(f"candidate_decisions 包含未知候选 ID: {cid!r}")
            if cid in seen_ids:
                raise ValueError(f"candidate_decisions 包含重复候选 ID: {cid!r}")
            if action not in _VALID_ACTIONS:
                raise ValueError(f"candidate_decisions 包含非法 action: {action!r}")

            seen_ids.add(cid)
            if action == "Same":
                same_ids.append(cid)
            elif action == "Conflict":
                conflict_ids.append(cid)

        if seen_ids != expected_ids:
            missing = sorted(expected_ids - seen_ids)
            raise ValueError(f"candidate_decisions 遗漏候选 ID: {missing}")

        if memory_content is None and not same_ids and not conflict_ids:
            return None

        event = MemoryDecisionEvent(
            event_id=uuid4().hex,
            conversation_id=conversation_id,
            new_memory_id=new_memory_id,
            memory_content=memory_content,
            memory_type=memory_type,
            same_ids=tuple(same_ids),
            conflict_ids=tuple(conflict_ids),
            candidate_snapshots=tuple(snapshots),
            reason=reason.strip(),
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        event.validate()
        return event
