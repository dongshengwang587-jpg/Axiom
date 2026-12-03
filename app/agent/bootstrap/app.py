"""Layer 3 — 应用层：组装 AgentWorker、监控、缓存总线，返回最终 AppRuntime。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from app.agent.bootstrap.infra import InfraRuntime
from app.agent.bootstrap.domain import DomainRuntime
from app.agent.llm.core import AgentExecutor
from app.agent.looping.core import AgentConsumeLoop
from app.agent.workers.memory_sync import MemorySyncWorker
from app.agent.looping.memory_decision import MemoryDecisionHandler
from app.agent.looping.ports import  AgentWorkerDeps
from app.agent.react.action import Action
from app.agent.react.reasoner import Reasoner
from app.agent.memory.cache_handler import make_cache_handler
from app.agent.bus.cache_bus import CacheBus
from app.agent.bus.queue import MessageBus
from app.agent.services.conversation import ConversationService
from app.agent.orchestration.fix_orchestrator import build_repair_factory
from app.agent.task.core import FixTaskExecutor
from app.agent.task.fix_generator import FixGenerator
from app.agent.services.approval import ApprovalService
from app.agent.services.tool_activity import ToolActivityService
from app.agent.services.attachments import AttachmentService

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AppRuntime:
    """应用运行时 — 所有字段均已完全构造，调用方无需检查 None。"""
    conversation_service: ConversationService
    bus: MessageBus
    cache_bus: CacheBus
    agent_consume_loop: AgentConsumeLoop
    memory_sync_worker: MemorySyncWorker
    approval_service: ApprovalService
    tool_activity: ToolActivityService | None = None
    attachment_service: AttachmentService | None = None
    _tasks: list[asyncio.Task[None]] = field(default_factory=list, init=False, repr=False)
    _started: bool = field(default=False, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    async def start(self) -> None:
        """启动应用级后台任务；重复调用不会创建重复消费者。"""
        if self._started:
            return
        if self._closed:
            raise RuntimeError("AppRuntime has already been closed")
        self._tasks = [
            asyncio.create_task(self.agent_consume_loop.run_forever(), name="agent-worker")
        ]
        self._tasks.append(asyncio.create_task(self.bus.dispatch_outbound(), name="message-bus-dispatch"))
        self._tasks.append(asyncio.create_task(self.cache_bus.run_forever(), name="cache-bus"))
        self._tasks.append(asyncio.create_task(
            self.memory_sync_worker.run_forever(),
            name="memory-sync-worker",
        ))
        self._started = True

        # 让后台协程获得一次执行机会，便于尽早暴露启动阶段异常。
        await asyncio.sleep(0)
        failed_tasks = [
            task
            for task in self._tasks
            if task.done() and not task.cancelled() and task.exception() is not None
        ]
        if failed_tasks:
            error = failed_tasks[0].exception()
            try:
                await self.close()
            except Exception:
                logger.exception("Failed to close runtime after startup failure")
            if error is not None:
                raise error

    async def close(self) -> None:
        """停止后台任务并在任务结束后关闭持久化资源。"""
        if self._closed:
            return

        self.agent_consume_loop.stop()
        self.cache_bus.stop()
        self.memory_sync_worker.stop()
        self.bus.stop()

        tasks = self._tasks
        for task in tasks:
            if not task.done():
                task.cancel()

        errors: list[Exception] = []
        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            errors.extend(
                result
                for result in results
                if isinstance(result, Exception)
                and not isinstance(result, asyncio.CancelledError)
            )

        self._tasks = []
        await self.approval_service.close()
        self._started = False
        self._closed = True

        if errors:
            raise ExceptionGroup("Errors occurred while closing AppRuntime", errors)


def build_app(infra: InfraRuntime, domain: DomainRuntime) -> AppRuntime:
    reasoner = Reasoner(
        provider=domain.provider,
        max_retries=infra.settings.llm_max_retries,
        retry_base_delay=infra.settings.llm_retry_base_delay_seconds,
        retry_max_delay=infra.settings.llm_retry_max_delay_seconds,
    )
    action = Action(registry=domain.tools, provider=domain.provider)

    executor = AgentExecutor(
        reasoner=reasoner,
        action=action,
        context=domain.react_context,
    )

    fix_generator = FixGenerator(
        executor=executor,
        tool_selection=domain.tool_selection,
        response_format_repair=domain.response_format_repairer,
        context=domain.fix_task_context,
        max_iterations=5
    )

    fix_task_executor = FixTaskExecutor(
        executor=executor,
        tool_selection=domain.tool_selection,
        response_format_repair=domain.response_format_repairer,
        context=domain.fix_task_context,
        max_iterations=5
    )

    factory = build_repair_factory(
        fix_generator=fix_generator,
        fix_executor=fix_task_executor,
    )

    domain.tools.update_context(factory)

    # 构建消息总线
    bus = MessageBus()
    approval_service = ApprovalService(
        infra.store.approvals, bus,
        timeout_seconds=infra.settings.approval_timeout_seconds,
    )
    domain.tools.set_approval_service(approval_service)
    tool_activity = ToolActivityService(infra.store.tool_calls, bus)
    domain.tools.set_activity_service(tool_activity)
    # 构建记忆一致性总线
    cache_bus = CacheBus()

    worker_deps = AgentWorkerDeps(
        bus=bus,
        executor=executor,
        memory_decision=MemoryDecisionHandler(
            domain.provider,
            memory_service=domain.memory_service,
        ),
        cache_bus=cache_bus,
    )
    memory_cache_handler = make_cache_handler(domain.memory_service)
    cache_bus.set_handler(memory_cache_handler)

    agent_consume_loop = AgentConsumeLoop(
        config=domain.work_config, tool_selection=domain.tool_selection,
        agent_deps=worker_deps, context=domain.context,
        response_format_repairer=domain.response_format_repairer,
        max_concurrent_runs=infra.settings.agent_max_concurrent_runs,
    )

    memory_sync_worker = MemorySyncWorker(
        domain.memory_retry_service,
        interval_seconds=60.0,
    )
    return AppRuntime(
        conversation_service=domain.conversation_service,
        bus=bus,
        cache_bus=cache_bus,
        agent_consume_loop=agent_consume_loop,
        memory_sync_worker=memory_sync_worker,
        approval_service=approval_service,
        tool_activity=tool_activity,
        attachment_service=domain.attachment_service,
    )
