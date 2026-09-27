from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import uuid4


@dataclass
class InboundMessage:
    """从 channel 传入的消息"""

    channel: str  # 来源渠道（如 "cli"、"slack"）
    sender: str  # 发送者标识
    conversation_id: str  # 会话 ID（用于路由回复）
    content: str
    run_id: str | None = None  # 一次 Agent 执行的关联 ID

    @property
    def conversation_key(self) -> str:
        """唯一会话标识，用于维护对话历史"""
        return f"{self.channel}:{self.conversation_id}"


@dataclass
class OutboundMessage:
    """agent 发出的消息"""

    channel: str  # 目标渠道
    conversation_id: str  # 目标会话 ID
    content: str
    run_id: str | None = None
    status: Literal["completed", "failed", "cancelled"] = "completed"
    event_id: str = field(default_factory=lambda: uuid4().hex)


@dataclass(frozen=True)
class ApprovalEvent:
    """中间通知，不是 Agent 最终回复；不得作为 assistant 消息入库。"""
    channel: str
    conversation_id: str
    run_id: str
    event_type: Literal["approval_requested", "approval_resolved"]
    approval: dict[str, Any]
    event_id: str = field(default_factory=lambda: uuid4().hex)


@dataclass(frozen=True)
class ToolCallEvent:
    channel: str
    conversation_id: str
    run_id: str
    tool_call: dict[str, Any]
    event_type: str = "tool_call_updated"
    event_id: str = field(default_factory=lambda: uuid4().hex)


OutboundEvent = OutboundMessage | ApprovalEvent | ToolCallEvent


@dataclass
class AgentProgress:
    """agent 处理中途的进度事件"""
    conversation_id: str
    phase: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)


# 向后兼容别名
InboundItem = InboundMessage
