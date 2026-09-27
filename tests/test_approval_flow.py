from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from app.domain.dto import ApprovalDTO, ExperimentDTO, TrainingCommandDTO
from app.services.approval import ApprovalService
from app.services.command_executor import ApprovedCommandExecutor
from app.services.control_handlers import StopTrainingHandler


@dataclass
class FakeApprovalWorkflowRepo:
    approvals: dict[str, ApprovalDTO]
    commands: dict[str, TrainingCommandDTO] = field(default_factory=dict)

    def list_approval_requests(
        self,
        status: str | None = None,
        limit: int = 50,
    ) -> list[ApprovalDTO]:
        requests = list(self.approvals.values())
        if status is not None:
            requests = [request for request in requests if request.status == status]
        return requests[:limit]

    def get_approval_request(self, approval_id: str) -> ApprovalDTO | None:
        return self.approvals.get(approval_id)

    def approve_and_create_command(
        self,
        approval_id: str,
        *,
        approved_by: str,
        decided_at: str,
    ) -> TrainingCommandDTO | None:
        request = self.approvals.get(approval_id)
        if request is None or request.status != "pending":
            return None
        self.approvals[approval_id] = replace(
            request,
            status="approved",
            approved_by=approved_by,
            decided_at=decided_at,
        )
        command = TrainingCommandDTO(
            id=f"command-{len(self.commands) + 1}",
            experiment_id=request.experiment_id,
            command=request.tool_name,
            status="queued",
            arguments=request.arguments,
            approval_request_id=request.id,
        )
        self.commands[command.id] = command
        return command

    def reject_if_pending(
        self,
        approval_id: str,
        *,
        approved_by: str,
        decided_at: str,
    ) -> bool:
        request = self.approvals.get(approval_id)
        if request is None or request.status != "pending":
            return False
        self.approvals[approval_id] = replace(
            request,
            status="rejected",
            approved_by=approved_by,
            decided_at=decided_at,
        )
        return True

    def claim_queued_command(
        self,
        command_id: str,
        *,
        started_at: str,
    ) -> TrainingCommandDTO | None:
        command = self.commands.get(command_id)
        if command is None or command.status != "queued":
            return None
        command = replace(command, status="running", started_at=started_at)
        self.commands[command_id] = command
        return command

    def finish_training_command(
        self,
        command_id: str,
        *,
        status: str,
        executed_at: str,
        error_message: str | None = None,
    ) -> bool:
        command = self.commands.get(command_id)
        if command is None or command.status != "running":
            return False
        self.commands[command_id] = replace(
            command,
            status=status,
            executed_at=executed_at,
            error_message=error_message,
        )
        return True


@dataclass
class FakeExperimentRepo:
    experiment: ExperimentDTO
    events: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)

    def get_experiment(self, experiment_id: str) -> ExperimentDTO | None:
        if experiment_id == self.experiment.id:
            return self.experiment
        return None

    def update_experiment_status(self, experiment_id: str, status: str) -> bool:
        if experiment_id != self.experiment.id:
            return False
        self.experiment = replace(self.experiment, status=status)
        return True

    def add_event(
        self,
        experiment_id: str,
        event_type: str,
        event_data: dict[str, Any] | None = None,
    ) -> str:
        self.events.append((experiment_id, event_type, event_data or {}))
        return "event-1"


class FailingHandler:
    def execute(
        self,
        experiment_id: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        raise RuntimeError("handler failed")


def _approval() -> ApprovalDTO:
    return ApprovalDTO(
        id="approval-1",
        experiment_id="exp-1",
        tool_name="stop_training",
        status="pending",
        requester="agent",
        arguments={"experiment_id": "exp-1", "reason": "unstable"},
    )


def _experiment() -> ExperimentDTO:
    return ExperimentDTO(
        id="exp-1",
        name="experiment",
        model_name="model",
        dataset_name="dataset",
        status="running",
    )


def test_approve_executes_command_and_records_success() -> None:
    repo = FakeApprovalWorkflowRepo({"approval-1": _approval()})
    experiments = FakeExperimentRepo(_experiment())
    executor = ApprovedCommandExecutor(
        approvals=repo,  # type: ignore[arg-type]
        handlers={"stop_training": StopTrainingHandler(experiments)},  # type: ignore[arg-type]
    )
    service = ApprovalService(repo, executor)  # type: ignore[arg-type]

    result = service.approve("approval-1", approved_by="tester")

    command = next(iter(repo.commands.values()))
    assert result["success"] is True
    assert repo.approvals["approval-1"].status == "approved"
    assert command.status == "succeeded"
    assert command.started_at is not None
    assert command.executed_at is not None
    assert experiments.experiment.status == "paused"


def test_same_approval_cannot_be_approved_twice() -> None:
    repo = FakeApprovalWorkflowRepo({"approval-1": _approval()})
    experiments = FakeExperimentRepo(_experiment())
    executor = ApprovedCommandExecutor(
        approvals=repo,  # type: ignore[arg-type]
        handlers={"stop_training": StopTrainingHandler(experiments)},  # type: ignore[arg-type]
    )
    service = ApprovalService(repo, executor)  # type: ignore[arg-type]

    first = service.approve("approval-1", approved_by="tester")
    second = service.approve("approval-1", approved_by="tester")

    assert first["success"] is True
    assert second["success"] is False
    assert len(repo.commands) == 1


def test_reject_creates_no_command() -> None:
    repo = FakeApprovalWorkflowRepo({"approval-1": _approval()})
    executor = ApprovedCommandExecutor(approvals=repo, handlers={})  # type: ignore[arg-type]
    service = ApprovalService(repo, executor)  # type: ignore[arg-type]

    result = service.reject("approval-1", approved_by="tester")

    assert result["success"] is True
    assert repo.approvals["approval-1"].status == "rejected"
    assert repo.commands == {}


def test_handler_failure_marks_command_failed() -> None:
    repo = FakeApprovalWorkflowRepo({"approval-1": _approval()})
    executor = ApprovedCommandExecutor(
        approvals=repo,  # type: ignore[arg-type]
        handlers={"stop_training": FailingHandler()},
    )
    service = ApprovalService(repo, executor)  # type: ignore[arg-type]

    result = service.approve("approval-1", approved_by="tester")

    command = next(iter(repo.commands.values()))
    assert result["success"] is False
    assert command.status == "failed"
    assert command.error_message == "handler failed"
    assert command.executed_at is not None
