from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from app.agent.domain.approval import ApprovalConflict
from app.entrance.web.service.service_container import BackendServices, get_services


router = APIRouter(prefix="/conversations/v1/conversations", tags=["approvals"])


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]


@router.get("/{conversation_id}/approvals")
async def list_pending_approvals(
    conversation_id: str,
    services: Annotated[BackendServices, Depends(get_services)],
):
    records = await services.approvals.list_pending(channel="web", conversation_id=conversation_id)
    return [record.public_data() for record in records]


@router.post("/{conversation_id}/runs/{run_id}/approvals/{approval_id}/decision")
async def decide_approval(
    conversation_id: str, run_id: str, approval_id: str,
    payload: ApprovalDecisionRequest,
    services: Annotated[BackendServices, Depends(get_services)],
):
    try:
        record = await services.approvals.decide(
            approval_id, payload.decision, channel="web",
            conversation_id=conversation_id, run_id=run_id, decided_by="web-user",
        )
    except KeyError as exc:
        raise HTTPException(404, "审批不存在或不属于该会话运行") from exc
    except ApprovalConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return record.public_data()
