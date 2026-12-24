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
from app.agent.services.approval import ApprovalService
from app.agent.services.auth import AuthService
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
    auth_service: AuthService | None = None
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

    async def close(self, *, shutdown_timeout: float = 3.0) -> None:
        """按依赖顺序优雅停止后台任务：先停新任务，再排空已接收记忆事件，最后停索引同步。"""
        if self._closed:
            return

        # 1. 停止接收新请求
        self.agent_consume_loop.stop()
        self.bus.stop()

        tasks = list(self._tasks)
        by_name = {task.get_name(): task for task in tasks}
        agent_and_bus = [
            task
            for name in ("agent-worker", "message-bus-dispatch")
            if (task := by_name.get(name)) is not None
        ]
        cache_task = by_name.get("cache-bus")
        sync_task = by_name.get("memory-sync-worker")
        others = [
            task
            for task in tasks
            if task not in agent_and_bus and task is not cache_task and task is not sync_task
        ]

        errors: list[Exception] = []

        # 2. 停止 Agent 主循环与消息分发
        for task in agent_and_bus + others:
            if not task.done():
                task.cancel()
        if agent_and_bus or others:
            results = await asyncio.gather(*(agent_and_bus + others), return_exceptions=True)
            errors.extend(
                result
                for result in results
                if isinstance(result, Exception)
                and not isinstance(result, asyncio.CancelledError)
            )

        # 3. 停止 CacheBus 新扫描，并有界等待已接收事件完成落库
        self.cache_bus.stop()
        if cache_task is not None:
            errors.extend(await self._await_or_cancel(cache_task, timeout=shutdown_timeout))

        # 4. 停止索引同步 Worker，并有界等待当前轮次结束
        self.memory_sync_worker.stop()
        if sync_task is not None:
            errors.extend(await self._await_or_cancel(sync_task, timeout=shutdown_timeout))

        self._tasks = []
        await self.approval_service.close()
        self._started = False
        self._closed = True

        if errors:
            raise ExceptionGroup("Errors occurred while closing AppRuntime", errors)

    @staticmethod
    async def _await_or_cancel(
        task: asyncio.Task[None],
        *,
        timeout: float,
    ) -> list[Exception]:
        if not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except asyncio.TimeoutError:
                task.cancel()
            except asyncio.CancelledError:
                if not task.cancelled():
                    raise
            except Exception:
                # 下方统一收集该任务错误，不能跳过其余 Worker 和审批服务的清理。
                pass
        result = (await asyncio.gather(task, return_exceptions=True))[0]
        if isinstance(result, Exception) and not isinstance(result, asyncio.CancelledError):
            return [result]
        return []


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

    # 构建消息总线
    bus = MessageBus()
    approval_service = ApprovalService(
        infra.store.approvals, bus,
        timeout_seconds=infra.settings.approval_timeout_seconds,
    )
    domain.tools.set_approval_service(approval_service)
    tool_activity = ToolActivityService(infra.store.tool_calls, bus)
    domain.tools.set_activity_service(tool_activity)
    # 构建记忆一致性总线（入队即持久化，支持重启恢复与失败退避）
    cache_bus = CacheBus(
        save_event=infra.store.memory.save_decision_event,
        list_pending_events=infra.store.memory.list_pending_decisions,
        fail_event=infra.store.memory.fail_decision_event,
    )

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
    domain.memory_service.on_index_work = memory_sync_worker.notify
    return AppRuntime(
        conversation_service=domain.conversation_service,
        bus=bus,
        cache_bus=cache_bus,
        agent_consume_loop=agent_consume_loop,
        memory_sync_worker=memory_sync_worker,
        approval_service=approval_service,
        tool_activity=tool_activity,
        attachment_service=domain.attachment_service,
        auth_service=AuthService(infra.store.auth),
    )
