from dataclasses import dataclass, field

from app.agent.bus.queue import MessageBus
from app.agent.llm.core import AgentExecutor
from app.agent.bus.cache_bus import CacheBus
from app.agent.looping.memory_decision import MemoryDecisionHandler

@dataclass
class LLMConfig:
    model: str = ""
    light_model: str = ""
    max_iterations: int = 10
    max_tokens: int = 8192


@dataclass
class MemoryConfig:
    pass

@dataclass
class AgentWorkerConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    # memory: MemoryConfig = field(default_factory=MemoryConfig)

@dataclass
class AgentWorkerDeps:
    # """agent 与各 channel 之间的异步消息总线"""
    bus: "MessageBus"
    # 核心运行处
    executor: "AgentExecutor"
    memory_decision: "MemoryDecisionHandler"
    # 缓存事件总线
    cache_bus: "CacheBus"
    # 记忆服务（供记忆决策层独立检索）


# 兼容已有导入；新代码使用 AgentWorkerConfig 和 AgentWorkerDeps。
AgentLoopConfig = AgentWorkerConfig
AgentLoopDeps = AgentWorkerDeps


