from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from app.agent.domain.dto import ExperimentDTO


@runtime_checkable
class ExperimentRepo(Protocol):
    """实验聚合根的读取接口。"""

    async def get_experiment(self, experiment_id: str) -> ExperimentDTO | None: ...
    async def list_experiments(
        self, status: str | None = None, limit: int = 20
    ) -> list[ExperimentDTO]: ...
    async def create_experiment(
        self,
        name: str,
        config: dict[str, Any] | None = None,
        status: str = "created",
    ) -> ExperimentDTO | None: ...
    async def query_experiment_status(self, experiment_id: str) -> ExperimentDTO: ...
    async def update_experiment_status(self, experiment_id: str, status: str) -> bool: ...
