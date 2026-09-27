from __future__ import annotations

from typing import Any

from app.agent.domain.dto import ExperimentDTO
from app.agent.repositories.experiment import ExperimentRepo

class ExperimentQueryService:
    """实验查询应用服务，统一业务校验、数据转换和统计逻辑。"""

    def __init__(self, experiments: ExperimentRepo) -> None:
        self._experiments = experiments


    async def create_experiment(self, experiment_config: dict) -> ExperimentDTO | None:
        name = experiment_config["name"]
        config = experiment_config["config"]
        return await self._experiments.create_experiment(name=name,config=config)

    async def list_experiments(self, status: str | None = None, limit: int = 20) -> dict[str, Any]:
        experiments = await self._experiments.list_experiments(
            status=status, limit=min(max(limit, 1), 100)
        )
        return {
            "experiments": [
                {
                    "id": exp.id,
                    "name": exp.name,
                    "status": exp.status,
                    "started_at": exp.started_at,
                    "config": exp.config,
                }
                for exp in experiments
            ]
        }

    async def query_experiments_status(self, experiment_id: str) -> str:
        experiment = await self._get_experiment(experiment_id)
        return experiment.status

    async def update_experiment_statue(self, experiment_id: str, new_status: str) -> ExperimentDTO | None:
        await self._experiments.update_experiment_status(experiment_id, new_status)

    async def _get_experiment(self, experiment_id: str) -> ExperimentDTO:
        experiment = await self._experiments.get_experiment(experiment_id)
        if experiment is None:
            raise ValueError(f"实验 {experiment_id} 不存在")
        return experiment
