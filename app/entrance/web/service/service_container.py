from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import Request

from app.entrance.web.service.conversations import WebChatService
from app.agent.services.approval import ApprovalService
from app.agent.services.auth import AuthService
from app.agent.services.tool_activity import ToolActivityService

if TYPE_CHECKING:
  from app.agent.bootstrap.app import AppRuntime


@dataclass
class BackendServices:
  conversations: WebChatService
  approvals: ApprovalService
  tool_activity: ToolActivityService | None = None
  auth: AuthService | None = None

def build_backend_services(runtime:AppRuntime):
  return BackendServices(
      conversations=WebChatService(
          bus=runtime.bus,
          conversation_history=runtime.conversation_service,
          attachments=runtime.attachment_service,
      ),
      approvals=runtime.approval_service,
      tool_activity=runtime.tool_activity,
      auth=runtime.auth_service,
  )

def get_services(request: Request) -> BackendServices:
  return request.app.state.services
