"""创建审批并等待决定。通知复用 MessageBus，决定直接唤醒对应 Future。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.agent.bus.events import ApprovalEvent
from app.agent.bus.queue import MessageBus
from app.agent.domain.approval import ApprovalConflict, ToolApproval
from app.agent.domain.execution import ExecutionOrigin
from app.agent.store.sqlstore.approval_store import ApprovalStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApprovalService:
    def __init__(self, store: ApprovalStore, bus: MessageBus, *, timeout_seconds: float = 300) -> None:
        if timeout_seconds <= 0:
            raise ValueError("审批超时必须大于 0")
        self.store = store
        self.bus = bus
        self.timeout_seconds = timeout_seconds
        self.owner_id = uuid4().hex
        self._waiting: dict[str, asyncio.Future[ToolApproval]] = {}
        self._lock = asyncio.Lock()
        self._closed = False

    async def _notify(self, approval: ToolApproval) -> None:
        await self.bus.publish_outbound(ApprovalEvent(
            channel=approval.channel, conversation_id=approval.conversation_id,
            run_id=approval.run_id,
            event_type="approval_requested" if approval.status == "pending" else "approval_resolved",
            approval=approval.public_data(),
        ))

    async def request(self, *, origin: ExecutionOrigin, tool_call_id: str,
                      tool_name: str, arguments: dict[str, Any], summary: str) -> ToolApproval:
        approval = ToolApproval(
            id=uuid4().hex, owner_id=self.owner_id, channel=origin.channel,
            conversation_id=origin.conversation_id, run_id=origin.run_id,
            tool_call_id=tool_call_id, tool_name=tool_name,
            arguments_json=json.dumps(arguments, ensure_ascii=False, allow_nan=False),
            summary=summary, created_at=_now(),
            expires_at=(datetime.now(timezone.utc) + timedelta(seconds=self.timeout_seconds)).isoformat(),
        )
        future: asyncio.Future[ToolApproval] = asyncio.get_running_loop().create_future()
        try:
            async with self._lock:
                if self._closed:
                    raise RuntimeError("审批服务已关闭")
                self._waiting[approval.id] = future
                await self.store.insert(approval)
                # 先登记等待对象并持久化，再通知，避免用户快速点击造成唤醒丢失。
                await self._notify(approval)
            try:
                return await asyncio.wait_for(asyncio.shield(future), self.timeout_seconds)
            except asyncio.TimeoutError:
                async with self._lock:
                    current = await self.store.get(approval.id)
                    if current is None:
                        raise RuntimeError("审批记录不存在")
                    if current.status == "pending":
                        current = await self._resolve(current, "expired")
                    return current
        except asyncio.CancelledError:
            async with self._lock:
                current = await self.store.get(approval.id)
                if current and current.status in {"pending", "approved"} and current.execution_status == "not_started":
                    await self._resolve(current, "cancelled")
            raise
        finally:
            self._waiting.pop(approval.id, None)
            if not future.done():
                future.cancel()

    async def _resolve(self, approval: ToolApproval, status: str, decided_by: str | None = None) -> ToolApproval:
        updated = await self.store.transition(approval, status=status, decided_at=_now(), decided_by=decided_by)
        future = self._waiting.get(approval.id)
        if future is not None and not future.done():
            future.set_result(updated)
        await self._notify(updated)
        return updated

    async def decide(self, approval_id: str, decision: str, *, channel: str,
                     conversation_id: str | None = None, run_id: str | None = None,
                     decided_by: str = "user") -> ToolApproval:
        if decision not in {"approved", "rejected"}:
            raise ValueError("只能批准或拒绝")
        async with self._lock:
            approval = await self.store.get(approval_id)
            if (approval is None or approval.owner_id != self.owner_id or approval.channel != channel
                    or (conversation_id is not None and approval.conversation_id != conversation_id)
                    or (run_id is not None and approval.run_id != run_id)):
                raise KeyError("审批不存在或不属于当前来源和运行")
            if approval.status != "pending":
                if approval.status == decision:
                    return approval  # 相同决定幂等，绝不再次执行工具。
                raise ApprovalConflict(f"审批已结束：{approval.status}")
            if approval.expires_at <= _now():
                await self._resolve(approval, "expired")
                raise ApprovalConflict("审批已过期")
            if self._closed or approval.id not in self._waiting:
                await self._resolve(approval, "cancelled")
                raise ApprovalConflict("原工具调用已结束，不能恢复执行")
            return await self._resolve(approval, decision, decided_by)

    async def claim(self, approval_id: str) -> ToolApproval:
        async with self._lock:
            approval = await self.store.get(approval_id)
            if (self._closed or approval is None or approval.owner_id != self.owner_id
                    or approval.status != "approved" or approval.execution_status != "not_started"):
                raise ApprovalConflict("审批不能被重复执行或已取消")
            return await self.store.transition(approval, execution_status="executing")

    async def finish(self, approval_id: str, execution_status: str) -> None:
        if execution_status not in {"succeeded", "failed", "unknown"}:
            raise ValueError("未知执行状态")
        async with self._lock:
            approval = await self.store.get(approval_id)
            if approval and approval.owner_id == self.owner_id and approval.execution_status == "executing":
                await self.store.transition(approval, execution_status=execution_status)

    async def abandon(self, approval_id: str) -> None:
        """领取期间也可能收到取消；未执行的审批作废，已开始的结果标为未知。"""
        async with self._lock:
            approval = await self.store.get(approval_id)
            if approval is None or approval.owner_id != self.owner_id:
                return
            if approval.status in {"pending", "approved"} and approval.execution_status == "not_started":
                await self._resolve(approval, "cancelled")
            elif approval.execution_status == "executing":
                await self.store.transition(approval, execution_status="unknown")

    async def list_pending(self, *, channel: str, conversation_id: str | None = None,
                           run_id: str | None = None) -> list[ToolApproval]:
        async with self._lock:
            items = await self.store.list_owned(self.owner_id)
            result = []
            for item in items:
                if item.status != "pending":
                    continue
                if item.expires_at <= _now():
                    await self._resolve(item, "expired")
                    continue
                if (item.channel == channel and (conversation_id is None or item.conversation_id == conversation_id)
                        and (run_id is None or item.run_id == run_id)):
                    result.append(item)
            return result

    async def approve(self, approval_id: str, *, approved_by: str, channel: str = "tui") -> dict[str, Any]:
        record = await self.decide(approval_id, "approved", channel=channel, decided_by=approved_by)
        return {"success": True, "approval": record.public_data()}

    async def reject(self, approval_id: str, *, approved_by: str, channel: str = "tui") -> dict[str, Any]:
        record = await self.decide(approval_id, "rejected", channel=channel, decided_by=approved_by)
        return {"success": True, "approval": record.public_data()}

    async def close(self) -> None:
        async with self._lock:
            self._closed = True
            for item in await self.store.list_owned(self.owner_id):
                if item.status in {"pending", "approved"} and item.execution_status == "not_started":
                    await self._resolve(item, "cancelled")
                elif item.execution_status == "executing":
                    await self.store.transition(item, execution_status="unknown")
