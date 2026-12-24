from __future__ import annotations

import asyncio
import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator

from app.entrance.web.service.service_container import BackendServices, get_services
from app.agent.bus.events import ApprovalEvent, ToolCallEvent
from app.agent.services.attachments import AttachmentError, MAX_MESSAGE_ATTACHMENTS

logger = logging.getLogger(__name__)


class CreateConversationRequest(BaseModel):
    title: str = Field(default="新对话", min_length=1, max_length=200)


class SendMessageRequest(BaseModel):
    question: str = Field(default="", max_length=10000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=MAX_MESSAGE_ATTACHMENTS)

    @model_validator(mode="after")
    def require_content(self) -> SendMessageRequest:
        if not self.question.strip() and not self.attachment_ids:
            raise ValueError("请输入消息或添加附件")
        return self


router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("/v1/conversations/{conversation_id}/attachments", status_code=201)
async def upload_attachment(
    conversation_id: str,
    file: UploadFile,
    services: Annotated[BackendServices, Depends(get_services)],
) -> dict[str, Any]:
    try:
        attachments = services.conversations.attachments
        if attachments is None:
            raise HTTPException(status_code=503, detail="附件服务尚未启用")
        return await attachments.upload(conversation_id, file)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception("文件写入失败")
        raise HTTPException(status_code=500, detail="文件保存失败，请稍后重试") from exc
    finally:
        await file.close()


@router.get("/v1/conversations/{conversation_id}/tool-calls")
async def list_tool_calls(
    conversation_id: str,
    services: Annotated[BackendServices, Depends(get_services)],
    limit: int = Query(default=500, ge=1, le=2000),
):
    records = await services.tool_activity.list_calls("web", conversation_id, limit) if services.tool_activity else []
    active_runs = sorted({item["run_id"] for item in records
                          if services.conversations.has_run(item["run_id"], conversation_id)
                          and services.conversations.is_run_active(item["run_id"], conversation_id)})
    return {"tool_calls": records, "active_runs": active_runs}


@router.post("/v1/conversations", status_code=201)
async def create_conversation(
    payload: CreateConversationRequest,
    services: Annotated[BackendServices, Depends(get_services)],
):
    return await services.conversations.create_conversation(payload.title)


@router.get("/v1/conversations")
async def list_conversations(
    services: Annotated[BackendServices, Depends(get_services)],
    limit: int = Query(default=50, ge=1, le=200),
):
    return await services.conversations.list_conversations(limit)


@router.get("/v1/conversations/{conversation_id}/messages")
async def list_conversation_messages(
    conversation_id: str,
    services: Annotated[BackendServices, Depends(get_services)],
):
    try:
        return await services.conversations.list_messages(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/v1/conversations/{conversation_id}/messages",
    status_code=202,
)
async def receive_conversations(
    conversation_id: str,
    payload: SendMessageRequest,
    request: Request,
    services: Annotated[BackendServices, Depends(get_services)],
) -> dict[str, Any]:
    try:
        run_id = await services.conversations.send_message(
            message=payload.question,
            conversation_id=conversation_id,
            attachment_ids=payload.attachment_ids,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return {
        "run_id": run_id,
        "status": "queued",
        "events_url": str(
            request.url_for(
                "conversation_run_events",
                conversation_id=conversation_id,
                run_id=run_id,
            )
        ),
    }


@router.get(
    "/v1/conversations/{conversation_id}/runs/{run_id}/events",
    name="conversation_run_events",
)
async def stream_conversation_run(
    conversation_id: str,
    run_id: str,
    request: Request,
    services: Annotated[BackendServices, Depends(get_services)],
) -> StreamingResponse:
    if not services.conversations.has_run(run_id, conversation_id):
        raise HTTPException(status_code=404, detail="run 不存在或不属于该会话")

    async def event_stream():
        cursor = request.headers.get("last-event-id")
        while True:
            if await request.is_disconnected():
                return

            try:
                message = await asyncio.wait_for(
                    services.conversations.receive_message(run_id, conversation_id, after_event_id=cursor),
                    timeout=15.0,
                )
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
                continue

            cursor = message.event_id
            if isinstance(message, ToolCallEvent):
                data = json.dumps({"run_id": message.run_id, "conversation_id": message.conversation_id,
                                   "tool_call": message.tool_call}, ensure_ascii=False)
                yield f"id: {cursor}\nevent: tool_call_updated\ndata: {data}\n\n"
                continue
            if isinstance(message, ApprovalEvent):
                data = json.dumps({"run_id": message.run_id, "conversation_id": message.conversation_id,
                                   "approval": message.approval}, ensure_ascii=False)
                yield f"id: {cursor}\nevent: {message.event_type}\ndata: {data}\n\n"
                continue

            event_name = {
                "completed": "run_completed",
                "failed": "run_failed",
                "cancelled": "run_cancelled",
            }[message.status]
            data = json.dumps(
                {
                    "run_id": message.run_id,
                    "conversation_id": message.conversation_id,
                    "status": message.status,
                    "content": message.content,
                },
                ensure_ascii=False,
            )
            yield f"id: {cursor}\nevent: {event_name}\ndata: {data}\n\n"
            return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
