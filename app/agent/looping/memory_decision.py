"""记忆决策处理器 — 调用 LLM 判断对话是否应存入长期记忆。"""

import json
import logging
from collections.abc import Callable, Awaitable

from app.agent.bus.events import SessionCacheEvent, SessionDeleteEvent
from app.agent.llm.provider import MessageBuilder
from app.agent.context.prompts import PROMPT_DETECT
from app.agent.memory.memory import MemoryService

logger = logging.getLogger(__name__)

_RETRIEVAL_K = 20


class MemoryDecisionHandler:
    """调用 LLM 判断一条对话交互的处理方式：对每条候选记忆独立决策 keep / delete。

    职责边界：
    - 独立检索更大范围的候选记忆（k=20），不依赖上下文构建的 k=4
    - 调 LLM + 构造事件 + 入队
    - 不关心记忆如何存储（那是 cache_handler 的事）
    - 不关心 VectorStore / Embedding 的具体实现
    """

    def __init__(
        self,
        provider: MessageBuilder,
        memory_service: MemoryService | None = None,
    ):
        self._provider = provider
        self._memory_service = memory_service

    async def decide_and_apply(
        self,
        *,
        user_message: str,
        assistant_response: str,
        conversation_id: str,
        enqueue_cache: Callable[[SessionCacheEvent | SessionDeleteEvent], Awaitable[None]],
    ) -> None:
        """独立检索候选记忆并执行删除 / 插入决策。"""

        # 1.获取最近几轮会话，有助于提取关键有用信息
        conversations = await self._memory_service.list_recent_messages(conversation_id)

        # 2.检索与当前会话相关的记忆
        message = f"user: {user_message}\n" + f"assistant: {assistant_response}\n"
        candidates = await self._retrieve_candidates(
            message,
            conversation_id=conversation_id,
        )
        logger.info(str(candidates))

        response = await self._provider.chat(
            messages=[
                {"role": "system", "content": PROMPT_DETECT},
                {
                    "role": "user",
                    "content": (
                        f"最近几轮会话:\n{conversations}\n\n"
                        f"用户最新消息:\n{message}\n\n"
                        f"候选已有记忆:\n{candidates}"
                    ),
                },
            ],
            tools=[],
            response_format={"type": "json_object"}
        )
        decision = json.loads(response.content)

        memory = decision.get("memory")
        candidate_decisions = decision.get("candidate_decisions", [])

        if memory:
            flag = False
            for candidate in candidate_decisions:
                if candidate.get("action") == "NotSame":
                    continue
                elif candidate.get("action") == "Same":
                    # 更新记忆的更新字段
                    pass
                elif candidate.get("action") == "Conflict":
                    await enqueue_cache(
                        SessionDeleteEvent(
                            delete_ids=candidate["id"]
                        )
                    )
                    flag = True
                    break
            if flag:
                await enqueue_cache(
                    SessionCacheEvent(
                        conversation_id=conversation_id,
                        user_message=memory,
                        assistant_response=assistant_response,
                        insert_assistant_response=True,
                    )
                )


    async def _retrieve_candidates(
        self,
        query: str,
        *,
        conversation_id: str | None = None,
    ) -> list[dict]:
        if self._memory_service is None:
            return []
        try:
            results = await self._memory_service.retrieve(
                query,
                query,
                k=_RETRIEVAL_K,
                conversation_id=conversation_id,
            )
            return [
                {"user_message": m["user_message"], "score": m["score"], "id_": m["id"]}
                for m in results
                if m["user_message"]
            ]
        except Exception:
            logger.exception("记忆决策独立检索失败")
            return []
