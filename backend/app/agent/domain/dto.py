from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ExperimentDTO:
    id: str
    name: str
    status: str
    config: dict[str, Any] | None = None
    started_at: str | None = None
    ended_at: str | None = None
    created_at: str | None = None


@dataclass(frozen=True)
class MetricDTO:
    experiment_id: str
    epoch: int
    step: int
    train_loss: float | None = None
    val_loss: float | None = None
    train_accuracy: float | None = None
    val_accuracy: float | None = None
    learning_rate: float | None = None
    gradient_norm: float | None = None
    gpu_utilization: float | None = None
    recorded_at: str | None = None


@dataclass(frozen=True)
class TrainingEventDTO:
    id: str
    experiment_id: str
    event_type: str
    event_data: dict[str, Any] | None = None
    created_at: str | None = None


@dataclass(frozen=True)
class ConversationDTO:
    id: str
    title: str
    created_at: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class MessageDTO:
    id: str | None
    conversation_id: str | None
    role: str | None
    content: str | None
    metadata: dict[str, Any] | None = None
    created_at: str | None = None


@dataclass(frozen=True)
class TaskDTO:
    id: str
    conversation_id: str
    goal: str
    status: str
    current_step: str | None = None
    state: dict[str, Any] | None = None
    created_at: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class MemoryDTO:
    id: str
    conversation_id: str
    content: str
    memory_type: str
    metadata: dict[str, Any] | None = None
    created_at: str | None = None
    updated_at: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    revision: int = 1
    last_mentioned_at: str | None = None


@dataclass(frozen=True)
class ApprovalDTO:
    id: str
    experiment_id: str | None
    tool_name: str
    status: str
    requester: str
    arguments: dict[str, Any] | None = None
    approved_by: str | None = None
    created_at: str | None = None
    decided_at: str | None = None


@dataclass(frozen=True)
class TrainingCommandDTO:
    id: str
    experiment_id: str | None
    command: str
    status: str
    arguments: dict[str, Any] | None = None
    approval_request_id: str | None = None
    error_message: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    executed_at: str | None = None


@dataclass(frozen=True)
class AnomalyDTO:
    id: str
    experiment_id: str
    anomaly_type: str
    severity: str
    status: str
    evidence: dict[str, Any] | None = None
    detected_at: str | None = None


@dataclass(frozen=True)
class DiagnosisDTO:
    id: str
    experiment_id: str | None
    conversation_id: str | None
    summary: str
    created_at: str | None = None
    evidence: list[dict[str, Any]] | None = None
    recommendations: list[str] | None = None


@dataclass(frozen=True)
class MetricIn:
    """数据摄入入口 DTO，定义在 domain 层而非基础设施。"""
    epoch: int
    step: int
    train_loss: float | None = None
    val_loss: float | None = None
    train_accuracy: float | None = None
    val_accuracy: float | None = None
    learning_rate: float | None = None
    gradient_norm: float | None = None
    gpu_utilization: float | None = None
    recorded_at: str | None = None

@dataclass
class AttachmentDTO:
    id: str
    conversation_id: str
    message_id: str | None
    original_name: str
    storage_path:str
    upload_status: str
    size_bytes:int
    created_at: str
    updated_at: str
    source: str = "local"
    staging_path: str | None = None
    expires_at: str | None = None

@dataclass(frozen=True)
class WorkSpaceQuery:
    id:str
    conversation_id: str
    file_path:str
    created_at: str
    updated_at: str

