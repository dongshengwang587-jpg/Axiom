import asyncio

from app.agent.bus.events.experiment_events import InExperimentEvent,OutExperimentEvent, AnalysisEvent


class ExperimentBus:
    """"实验总线，负责实验生命周期时间的管理"""
    def __init__(self):
        self.in_experiment_events:asyncio.Queue[InExperimentEvent] = asyncio.Queue()
        self.out_experiment_events:asyncio.Queue[OutExperimentEvent] = asyncio.Queue()
        self.analysis_events:asyncio.Queue[AnalysisEvent] = asyncio.Queue()

    async def consume_in_experiment_events(self) ->InExperimentEvent:
        while True:
            event = await self.in_experiment_events.get()
            return event

    async def publish__in_experiment_events(self, conversation_id:str, experiment_id:str,channel:str,log_dir:str,experiment_status:str)-> None:
        await self.in_experiment_events.put(self.to_in_experiment_event(conversation_id,experiment_id,channel,log_dir,experiment_status))

    async def consume_out_experiment_events(self) ->OutExperimentEvent:
        while True:
            event = await self.out_experiment_events.get()
            return event

    async def publish_out_experiment_events(self, event:OutExperimentEvent)-> None:
        await self.out_experiment_events.put(event)

    async def consume_analysis_event(self) ->AnalysisEvent:
        while True:
            event = await self.analysis_events.get()
            return event

    async def publish_analysis_event(self, conversation_id:str,experiment_id:str,log_dir:str) -> None:
        await self.analysis_events.put(self.to_analysis_event(conversation_id,experiment_id,log_dir))
    @staticmethod
    def to_in_experiment_event(conversation_id:str, experiment_id:str,channel:str,log_dir:str,experiment_status:str) -> InExperimentEvent:
        return InExperimentEvent(conversation_id, experiment_id,channel,log_dir,experiment_status)
    @staticmethod
    def to_analysis_event(conversation_id:str,experiment_id:str,log_dir:str):
        return AnalysisEvent(conversation_id, experiment_id,log_dir)


