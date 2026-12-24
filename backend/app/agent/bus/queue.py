import asyncio
import logging
from collections import deque
from collections.abc import Callable, Awaitable

from app.agent.bus.events import InboundMessage
from app.agent.bus.events import ApprovalEvent, ToolCallEvent, OutboundEvent, OutboundMessage

logger = logging.getLogger(__name__)

class MessageBus:

    def __init__(self) -> None:
        self._running = False
        self._inbound: deque[InboundMessage] = deque()
        self._outbound: deque[OutboundEvent] = deque()
        self._busy_conversations: set[str] = set()
        self._subscribers: dict[
            str, list[Callable[[OutboundEvent], Awaitable[None]]]
        ] = {}
        self._in_condition = asyncio.Condition()
        self._out_condition = asyncio.Condition()

    async def publish_inbound(self, message: InboundMessage) -> None:
        """channel → agent"""
        async with self._in_condition:
            self._inbound.append(message)
            self._in_condition.notify_all()

    async def consume_inbound(self) -> InboundMessage:
        """挂起并等待可消费消息"""
        async with self._in_condition:
            while True:
                for index, msg in enumerate(self._inbound):
                    key = msg.conversation_id
                    if key not in self._busy_conversations:
                        del self._inbound[index]
                        self._busy_conversations.add(key)
                        return msg

                # 没有可执行请求：释放锁并等待通知。
                # 被唤醒后重新获取锁，再检查队列。
                await self._in_condition.wait()

    async def publish_outbound(self, message: OutboundEvent) -> None:
        """agent->channel"""
        async with self._out_condition:
            self._outbound.append(message)
            self._out_condition.notify_all()

    async def consume_outbound(self) -> OutboundEvent:
        async with self._out_condition:
            while True:
                if self.outbound_size!=0:
                    return self._outbound.popleft()
                await self._out_condition.wait()

    async def complete(self, message: InboundMessage) -> None:
        """会话消息处理结束，解除该会话消息不可处理状态"""
        async with self._in_condition:
            self._busy_conversations.discard(message.conversation_id)
            self._in_condition.notify_all()

    def subscribe_outbound(
        self,
        channel: str,
        callback: Callable[[OutboundEvent], Awaitable[None]],
    ) -> None:
        """订阅某 channel 的出站消息"""
        self._subscribers.setdefault(channel, []).append(callback)

    async def dispatch_outbound(self) -> None:
        """后台任务：将出站消息分发给对应 channel 的订阅者。

        发送失败时退避 2s 重试一次；仍失败则向用户发送降级错误通知，不静默丢弃。
        """
        self._running = True
        while self._running:
            try:
                msg = await asyncio.wait_for(self.consume_outbound(), timeout=1.0)

                for cb in self._subscribers.get(msg.channel, []):
                    try:
                        await cb(msg)
                    except Exception as first_err:
                        logger.warning(
                            f"分发消息到 {msg.channel} 首次失败，2s 后重试: {first_err}"
                        )
                        await asyncio.sleep(2)
                        try:
                            await cb(msg)
                        except Exception as second_err:
                            logger.error(
                                f"分发消息到 {msg.channel} 重试仍失败，发送降级通知: {second_err}"
                            )
                            if isinstance(msg, (ApprovalEvent, ToolCallEvent)):
                                # 审批仍可通过待审批查询找回；通知失败不能伪造成 run_failed。
                                logger.error("过程通知未送达，可通过记录查询恢复：%s", msg.event_id)
                                continue
                            fallback = OutboundMessage(
                                channel=msg.channel,
                                conversation_id=msg.conversation_id,
                                content="（消息发送失败，请稍后重试）",
                                run_id=msg.run_id,
                                status="failed",
                            )
                            try:
                                await cb(fallback)
                            except Exception:
                                logger.error(
                                    f"降级通知也失败，消息彻底丢失  channel={msg.channel} "
                                    f"chat_id={msg.conversation_id}"
                                )
            except asyncio.TimeoutError:
                continue

    def stop(self) -> None:
        self._running = False

    @property
    def inbound_size(self) -> int:
        return len(self._inbound)

    @property
    def outbound_size(self) -> int:
        return len(self._outbound)
