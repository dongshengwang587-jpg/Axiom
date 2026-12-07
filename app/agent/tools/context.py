from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.agent.services.workspace import WorkSpaceService

if TYPE_CHECKING:
    from app.agent.tools.sandbox_tools import SandboxToolManager


@dataclass(frozen=True)
class ToolContext:
    workspace_dir: str
    workspace_service: WorkSpaceService
    sandbox_manager: SandboxToolManager | None = None


