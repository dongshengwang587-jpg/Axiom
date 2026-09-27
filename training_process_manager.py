import logging
from dataclasses import dataclass
import asyncio

from app.agent.bus.experiment_bus import ExperimentBus
from app.agent.services.experiment_query import ExperimentQueryService

logger = logging.getLogger(__name__)

@dataclass
class TrainingProcess:
  experiment_id: str
  process: asyncio.subprocess.Process
  watcher: asyncio.Task[None] | None = None


class TrainingProcessManager:
    """训练子进程管理器"""
    def __init__(self,experiment_bus:ExperimentBus,experiment_service:ExperimentQueryService) -> None:
        self.processes: dict[str, TrainingProcess] = {}
        self.experiment_bus = experiment_bus
        self.experiment_service = experiment_service

    def add(self, experiment_id: str, process:asyncio.subprocess.Process,task:asyncio.Task):
        self.processes[experiment_id] = self._to_train_process(experiment_id, process,task)

    async def pop(self,experiment_id: str):
        self.processes.pop(experiment_id, None)

    @staticmethod
    def _to_train_process(experiment_id:str,process:asyncio.subprocess.Process,task:asyncio.Task):
        return TrainingProcess(experiment_id,process,task)

    async def watch_process(self, conversation_id:str, experiment_id:str,log_dir:str, process:asyncio.subprocess.Process):
        await process.wait()

        return_code = process.returncode

        try:
            if return_code == 0:
                await self.experiment_service.update_experiment_statue(experiment_id,"end")
                # 向分析 worker 发送消息。
                return await self.experiment_bus.publish_analysis_event(
                    experiment_id=experiment_id,
                    log_dir=log_dir,
                    conversation_id=conversation_id,
                )
                pass
            else:
                logger.warning(
                    "实验 %s 进程退出，返回码：%s",
                    experiment_id,
                    return_code,
                )
        finally:

            await self.experiment_service.update_experiment_statue(experiment_id,"failed")

    async def send(self,conversation_id:str, experiment_id:str,channel:str,log_dir:str,experiment_status:str) -> None:
        await self.experiment_bus.publish__in_experiment_events(conversation_id, experiment_id,channel,log_dir,experiment_status)




