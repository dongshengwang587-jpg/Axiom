"""工具状态展示服务：记录真实执行状态，不推断任务目标是否实现。"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from app.agent.bus.events import ToolCallEvent
from app.agent.bus.queue import MessageBus
from app.agent.store.sqlstore.tool_call_store import ToolCallStore

logger = logging.getLogger(__name__)
ACTIVE_STATUSES = {"received", "waiting_approval", "running"}


def preview(value: object) -> str:
    """展示副本限制长度并隐藏常见凭据字段，不改变工具实际参数。"""
    def redact(item, depth=0):
        if depth > 12:
            return "[层级过深]"
        if isinstance(item, dict):
            return {str(k): "[已隐藏]" if any(word in str(k).lower() for word in
                    ("password", "secret", "api_key", "authorization", "access_token"))
                    else redact(v, depth + 1) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [redact(v, depth + 1) for v in item[:100]]
        return item
    try:
        text = json.dumps(redact(value), ensure_ascii=False, indent=2, default=str)
    except Exception:
        text = "[无法展示此结果]"
    return text if len(text) <= 12000 else text[:12000] + "\n…[展示内容已截断]"


class ToolActivityService:
    def __init__(self, store: ToolCallStore, bus: MessageBus):
        self.store = store
        self.bus = bus
        self.owner_id = uuid4().hex

    async def publish(self, record: dict) -> None:
        snapshot = {**record, "owner_id": self.owner_id}
        try:
            await self.store.save(snapshot)
        except Exception:
            logger.exception("保存工具调用记录失败：%s", record["id"])
        try:
            await self.bus.publish_outbound(ToolCallEvent(
                channel=record["channel"], conversation_id=record["conversation_id"],
                run_id=record["run_id"], tool_call=dict(record),
            ))
        except Exception:
            logger.exception("发送工具调用事件失败：%s", record["id"])

    async def list_calls(self, channel: str, conversation_id: str, limit: int = 500) -> list[dict]:
        records = await self.store.list_calls(channel, conversation_id, limit)
        for record in records:
            owner = record.pop("owner_id", None)
            if owner != self.owner_id and record["status"] in ACTIVE_STATUSES:
                record["status"] = "interrupted"
                record["error"] = "原运行已结束或不在当前服务进程中，执行结果未知。"
        return records


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()
