from dataclasses import dataclass


@dataclass(frozen=True)
class InExperimentEvent:
    conversation_id:str
    experiment_id: str
    channel: str
    log_dir: str
    experiment_status:str

@dataclass(frozen=True)
class OutExperimentEvent:
    pass

@dataclass
class AnalysisEvent:
    conversation_id:str
    experiment_id: str
    log_dir:str


