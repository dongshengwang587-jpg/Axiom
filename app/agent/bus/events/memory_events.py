from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SessionCacheEvent:
    """会话缓存事件：在后台异步写入向量数据库"""

    conversation_id: str
    user_message: str
    assistant_response: str
    insert_assistant_response: bool


@dataclass
class SessionDeleteEvent:
    """记忆删除事件，在后台异步删除向量数据库中指定数据"""

    delete_ids: str