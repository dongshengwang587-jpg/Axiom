from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from app.agent.services.experiment_query import ExperimentQueryService
from app.agent.services.workspace import WorkSpaceService
from app.agent.services.file_upload import UploadFileService

if TYPE_CHECKING:
    from app.agent.orchestration.fix_orchestrator import RepairOrchestrator
if TYPE_CHECKING:
    from app.agent.tools.sandbox_tools import SandboxToolManager


@dataclass(frozen=True)
class ToolContext:
    workspace_dir: str
    experiment_query: ExperimentQueryService
    workspace_service:WorkSpaceService
    upload_service:UploadFileService
    sandbox_manager: SandboxToolManager | None = None
    repair_orchestrator_factory: Callable[[], RepairOrchestrator] | None = None


