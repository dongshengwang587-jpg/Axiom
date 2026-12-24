"""工具审批的数据与异常，不依赖界面或工具实现。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ToolApproval:
    id: str
    owner_id: str
    channel: str
    conversation_id: str
    run_id: str
    tool_call_id: str
    tool_name: str
    arguments_json: str
    summary: str
    created_at: str
    expires_at: str
    status: str = "pending"
    execution_status: str = "not_started"
    decided_at: str | None = None
    decided_by: str | None = None

    @property
    def arguments(self) -> dict[str, Any]:
        # 每次返回副本，调用方不能改变已批准的参数。
        return json.loads(self.arguments_json)

    def public_data(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("owner_id")
        data.pop("arguments_json")
        data["arguments"] = self.arguments
        return data


class ApprovalConflict(ValueError):
    """审批已结束、执行器不存在，或决定与已有状态冲突。"""


class ApprovalStopped(Exception):
    """拒绝、到期或取消属于用户控制结果，不能触发自动修复。"""

    def __init__(self, approval: ToolApproval):
        self.approval = approval
        reasons = {"rejected": "用户拒绝", "expired": "审批等待超时", "cancelled": "审批已取消"}
        super().__init__(f"{reasons.get(approval.status, '审批未通过')}，未执行工具 {approval.tool_name}。")
