from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.agent.domain.memory_decision import (  # noqa: F401
    MemoryCandidateSnapshot, MemoryDecisionEvent,
)


@dataclass
class SessionCacheEvent:
    """会话缓存事件：在后台异步写入本地记忆与向量存储"""

    conversation_id: str
    memory_content: str
    memory_type: str


@dataclass
class SessionDeleteEvent:
    """记忆删除事件，在后台异步删除本地记忆与向量存储中指定数据"""

    delete_ids: str


@dataclass
class SessionUpdateEvent:
    """记忆更新事件"""
    update_ids: str
    update_content: dict[str,Any]
