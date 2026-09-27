from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from app.domain.dto import ApprovalDTO, ExperimentDTO, MetricDTO
from app.services.control import ControlService
from app.services.experiment_query import ExperimentQueryService
from app.services.training_diagnosis import TrainingDiagnosisService
from app.tools.context import ToolContext
from app.tools.training_control_tools import StopTrainingTool
from app.tools.experiment_tools import GetTrainingMetricsTool
from app.tools.tool_registry import ToolRegistry


@dataclass
class FakeExperimentRepo:
    experiments: dict[str, ExperimentDTO]

    def get_experiment(self, experiment_id: str) -> ExperimentDTO | None:
        return self.experiments.get(experiment_id)

    def list_experiments(self, status: str | None = None, limit: int = 20) -> list[ExperimentDTO]:
        items = list(self.experiments.values())
        if status is not None:
            items = [item for item in items if item.status == status]
        return items[:limit]


@dataclass
class FakeMetricRepo:
    metrics: dict[str, list[MetricDTO]] = field(default_factory=dict)

    def list_metrics(self, experiment_id: str, limit: int = 20) -> list[MetricDTO]:
        return self.metrics.get(experiment_id, [])[:limit]

    def get_latest_metric(self, experiment_id: str) -> MetricDTO | None:
        items = self.metrics.get(experiment_id, [])
        return items[0] if items else None

    def get_metric_count(self, experiment_id: str) -> int:
        return len(self.metrics.get(experiment_id, []))

    def list_events(
        self,
        experiment_id: str,
        event_types: list[str] | None = None,
        limit: int = 50,
    ) -> list[Any]:
        return []


@dataclass
class FakeApprovalRepo:
    requests: list[dict[str, Any]] = field(default_factory=list)

    def create_approval_request(
        self, tool_name: str, experiment_id: str, arguments: dict[str, Any]
    ) -> ApprovalDTO:
        self.requests.append(
            {
                "tool_name": tool_name,
                "experiment_id": experiment_id,
                "arguments": arguments,
            }
        )
        return ApprovalDTO(
            id=f"approval-{len(self.requests)}",
            experiment_id=experiment_id,
            tool_name=tool_name,
            status="pending",
            requester="agent",
            arguments=arguments,
        )


def _experiment(experiment_id: str = "exp-1") -> ExperimentDTO:
    return ExperimentDTO(
        id=experiment_id,
        name=experiment_id,
        model_name="model",
        dataset_name="dataset",
        status="running",
    )


def test_experiment_query_service_builds_metric_trends() -> None:
    experiments = FakeExperimentRepo({"exp-1": _experiment()})
    metrics = FakeMetricRepo(
        {
            "exp-1": [
                MetricDTO("exp-1", epoch=1, step=10, train_loss=0.8),
                MetricDTO("exp-1", epoch=2, step=20, train_loss=0.5),
            ]
        }
    )
    service = ExperimentQueryService(experiments, metrics)  # type: ignore[arg-type]

    result = service.get_training_metrics("exp-1", last_n=20)

    assert result["count"] == 2
    assert result["summary"]["train_loss"] == {
        "start": 0.8,
        "end": 0.5,
        "absolute_change": -0.3,
        "direction": "down",
    }


def test_diagnosis_service_validates_experiment() -> None:
    service = TrainingDiagnosisService(
        FakeExperimentRepo({}),
        FakeMetricRepo(),  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="missing"):
        service.detect_anomalies("missing")


def test_control_service_creates_approval_request() -> None:
    approvals = FakeApprovalRepo()
    service = ControlService(
        approvals=approvals,  # type: ignore[arg-type]
        experiments=FakeExperimentRepo({"exp-1": _experiment()}),  # type: ignore[arg-type]
    )

    result = service.request_stop("exp-1", "unstable loss")

    assert result["status"] == "pending_approval"
    assert approvals.requests[0]["arguments"] == {
        "experiment_id": "exp-1",
        "reason": "unstable loss",
    }


class QuerySpy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def get_training_metrics(self, experiment_id: str, last_n: int) -> dict:
        self.calls.append((experiment_id, last_n))
        return {"delegated": True}


class ControlRequestSpy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def request_control(self, tool_name: str, arguments: dict[str, Any]) -> dict:
        self.calls.append((tool_name, arguments))
        return {"status": "pending_approval", "approval_request_id": "approval-1"}


def test_read_only_tool_delegates_to_service() -> None:
    query = QuerySpy()
    context = ToolContext(
        experiment_query=query,  # type: ignore[arg-type]
        training_diagnosis=object(),  # type: ignore[arg-type]
        task_id="task",
    )

    assert GetTrainingMetricsTool().execute(context, "exp-1", 12) == {"delegated": True}
    assert query.calls == [("exp-1", 12)]


def test_registry_converts_control_tool_to_approval_request() -> None:
    requests = ControlRequestSpy()
    context = ToolContext(
        experiment_query=object(),  # type: ignore[arg-type]
        training_diagnosis=object(),  # type: ignore[arg-type]
        task_id="task",
    )
    registry = ToolRegistry(
        ctx=context,
        control_requests=requests,  # type: ignore[arg-type]
    )
    registry.register(StopTrainingTool())

    result = registry.execute(
        "stop_training",
        {"experiment_id": "exp-1", "reason": "unstable loss"},
    )

    assert result.output["success"] is True
    assert result.output["data"]["status"] == "pending_approval"
    assert requests.calls == [
        (
            "stop_training",
            {"experiment_id": "exp-1", "reason": "unstable loss"},
        )
    ]


def test_registry_filters_tool_schemas_by_permission() -> None:
    context = ToolContext(
        experiment_query=object(),  # type: ignore[arg-type]
        training_diagnosis=object(),  # type: ignore[arg-type]
        task_id="task",
    )
    registry = ToolRegistry(
        ctx=context,
        control_requests=ControlRequestSpy(),
    )
    registry.register_all([GetTrainingMetricsTool(), StopTrainingTool()])

    read_only_schemas = registry.get_tool_schemas({"read_only"})
    control_schemas = registry.get_tool_schemas({"control"})

    assert [schema["name"] for schema in read_only_schemas] == ["get_training_metrics"]
    assert [schema["name"] for schema in control_schemas] == ["stop_training"]
    assert registry.tool_schemas == registry.get_tool_schemas()


def test_control_tool_cannot_be_executed_directly() -> None:
    context = ToolContext(
        experiment_query=object(),  # type: ignore[arg-type]
        training_diagnosis=object(),  # type: ignore[arg-type]
        task_id="task",
    )

    with pytest.raises(RuntimeError, match="ToolRegistry"):
        StopTrainingTool().execute(
            context,
            experiment_id="exp-1",
            reason="unstable loss",
        )


def test_control_service_rejects_unknown_control_tool() -> None:
    approvals = FakeApprovalRepo()
    service = ControlService(
        approvals=approvals,  # type: ignore[arg-type]
        experiments=FakeExperimentRepo({"exp-1": _experiment()}),  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="unsupported_control"):
        service.request_control(
            "unsupported_control",
            {"experiment_id": "exp-1"},
        )

    assert approvals.requests == []


def test_control_service_validates_learning_rate_before_request() -> None:
    approvals = FakeApprovalRepo()
    service = ControlService(
        approvals=approvals,  # type: ignore[arg-type]
        experiments=FakeExperimentRepo({"exp-1": _experiment()}),  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="learning_rate"):
        service.request_control(
            "update_learning_rate",
            {"experiment_id": "exp-1", "learning_rate": 0},
        )

    assert approvals.requests == []
