from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SessionCacheEvent:
    """会话缓存事件：在后台异步写入本地记忆与向量存储"""

    conversation_id: str
    user_message: str
    assistant_response: str
    insert_assistant_response: bool


@dataclass
class SessionDeleteEvent:
    """记忆删除事件，在后台异步删除本地记忆与向量存储中指定数据"""

    delete_ids: str