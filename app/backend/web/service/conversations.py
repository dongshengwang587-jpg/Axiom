"""Web 聊天接入：持久化对话记录并将 Agent 回复路由回对应 run。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from uuid import uuid4
from time import monotonic

from app.agent.bus.events import ApprovalEvent, ToolCallEvent, InboundMessage, OutboundEvent
from app.agent.bus.queue import MessageBus
from app.agent.domain.dto import ConversationDTO, MessageDTO
from app.agent.services.conversation import ConversationService as ConversationHistoryService

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _RunChannel:
    conversation_id: str
    messages: list[OutboundEvent] = field(default_factory=list)
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    finished_at: float | None = None


class WebChatService:
    """协调 Web 请求、会话持久化、Agent 总线和 SSE 消息队列。"""

    CHANNEL = "web"

    def __init__(
        self,
        bus: MessageBus,
        conversation_history: ConversationHistoryService,
    ) -> None:
        self.bus = bus
        self.conversation_history = conversation_history
        self._runs: dict[str, _RunChannel] = {}
        self.bus.subscribe_outbound(self.CHANNEL, self._on_agent_message)

    async def create_conversation(self, title: str = "新对话") -> ConversationDTO:
        return await self.conversation_history.get_or_create(None, title)

    async def list_conversations(self, limit: int = 50) -> list[ConversationDTO]:
        return await self.conversation_history.list_recent(
            limit, include_empty=False
        )

    async def list_messages(self, conversation_id: str) -> list[MessageDTO]:
        await self.conversation_history.get_or_create(conversation_id, "")
        return await self.conversation_history.list_messages(conversation_id)

    async def send_message(self, message: str, conversation_id: str) -> str:
        """保存用户消息、创建 run，并将请求送入 Agent。返回 run_id。"""
        await self.conversation_history.get_or_create(conversation_id, "")

        run_id = uuid4().hex
        self._runs[run_id] = _RunChannel(conversation_id=conversation_id)

        try:
            await self.conversation_history.add_message(
                conversation_id,
                "user",
                message,
                metadata={"channel": self.CHANNEL, "run_id": run_id},
            )
            await self.bus.publish_inbound(
                InboundMessage(
                    channel=self.CHANNEL,
                    sender="web",
                    conversation_id=conversation_id,
                    content=message,
                    run_id=run_id,
                )
            )
        except Exception:
            self._runs.pop(run_id, None)
            raise

        return run_id

    async def _on_agent_message(self, message: OutboundEvent) -> None:
        """先持久化 Agent 回复，再放入对应 run 的 SSE 队列。"""
        if message.run_id is None:
            logger.warning("收到没有 run_id 的 Web 出站消息，无法关联 SSE")
            return

        run = self._runs.get(message.run_id)
        if run is None or run.conversation_id != message.conversation_id:
            logger.warning(
                "Web 出站消息没有匹配的 run 队列：run_id=%s conversation_id=%s",
                message.run_id,
                message.conversation_id,
            )
            return

        async with run.condition:
            if any(item.event_id == message.event_id for item in run.messages):
                return
            if not isinstance(message, (ApprovalEvent, ToolCallEvent)):
                await self.conversation_history.add_message(
                    message.conversation_id, "assistant", message.content,
                    metadata={"channel": self.CHANNEL, "status": message.status, "run_id": message.run_id},
                )
                run.finished_at = monotonic()
            run.messages.append(message)
            run.condition.notify_all()

    def has_run(self, run_id: str, conversation_id: str) -> bool:
        # 终态保留十分钟供 SSE 断线重放；历史回复仍在数据库中。
        for old_id, old in list(self._runs.items()):
            if old.finished_at is not None and monotonic() - old.finished_at > 600:
                self._runs.pop(old_id, None)
        run = self._runs.get(run_id)
        return run is not None and run.conversation_id == conversation_id

    def is_run_active(self, run_id: str, conversation_id: str) -> bool:
        run = self._runs.get(run_id)
        return run is not None and run.conversation_id == conversation_id and run.finished_at is None

    async def receive_message(self, run_id: str, conversation_id: str,
                              *, after_event_id: str | None = None) -> OutboundEvent:
        """按事件游标读取，不从共享队列删除，断线重连可以重放。"""
        run = self._runs.get(run_id)
        if run is None or run.conversation_id != conversation_id:
            raise KeyError("run 不存在或不属于该会话")

        async with run.condition:
            while True:
                index = 0
                if after_event_id is not None:
                    index = next((i + 1 for i, item in enumerate(run.messages)
                                  if item.event_id == after_event_id), 0)
                if index < len(run.messages):
                    return run.messages[index]
                await run.condition.wait()
