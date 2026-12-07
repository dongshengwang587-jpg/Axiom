"""缓存事件总线 — 持久化事件接收、异步消费与故障恢复。"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import aiosqlite

from app.agent.bus.events import (
    MemoryDecisionEvent,
    SessionCacheEvent,
    SessionDeleteEvent,
    SessionUpdateEvent,
)

logger = logging.getLogger(__name__)

CacheEvent = (
    MemoryDecisionEvent
    | SessionCacheEvent
    | SessionDeleteEvent
    | SessionUpdateEvent
)
CacheHandler = Callable[[CacheEvent], Awaitable[Any]]


class _FailDecisionCallback(Protocol):
    async def __call__(
        self,
        event_id: str,
        error: str,
        *,
        retryable: bool,
        max_attempts: int = 5,
    ) -> None: ...


class CacheBus:
    """管理记忆决策事件的可靠接收与后台异步消费。

    职责边界：
    - 入队前通过注入回调将 MemoryDecisionEvent 持久化，避免进程退出丢失
    - 启动及运行期间定期扫描到期未处理事件并重新投递
    - 区分可重试错误与不可重试错误；CancelledError 不吞没且保留待恢复状态
    - 完全独立于 MessageBus，生命周期由调用方控制
    """

    def __init__(
        self,
        *,
        save_event: Callable[[MemoryDecisionEvent], Awaitable[None]] | None = None,
        list_pending_events: Callable[[], Awaitable[list[MemoryDecisionEvent]]] | None = None,
        fail_event: _FailDecisionCallback | None = None,
        recovery_interval_seconds: float = 5.0,
    ) -> None:
        if recovery_interval_seconds <= 0:
            raise ValueError("recovery_interval_seconds must be greater than 0")
        self._queue: asyncio.Queue[CacheEvent] = asyncio.Queue()
        self._queued_event_ids: set[str] = set()
        self._handler: CacheHandler | None = None
        self._save_event = save_event
        self._list_pending_events = list_pending_events
        self._fail_event = fail_event
        self._recovery_interval_seconds = recovery_interval_seconds
        self._running = False
        self._stop_event = asyncio.Event()

    def set_handler(self, handler: CacheHandler) -> None:
        """注册缓存处理回调（由 bootstrap 层注入 MemoryService 逻辑）。"""
        self._handler = handler

    async def enqueue(self, event: CacheEvent) -> None:
        """持久化（若为决策事件）并通知后台消费者。返回即表示事件已可靠接收。"""
        if self._stop_event.is_set():
            raise RuntimeError("CacheBus has stopped accepting events")
        if isinstance(event, MemoryDecisionEvent):
            event.validate()
            if self._save_event is None:
                raise RuntimeError("MemoryDecisionEvent requires a persistence callback")
            await self._save_event(event)
            self._put_decision_if_not_queued(event)
            return

        await self._queue.put(event)

    async def recover_pending(self) -> int:
        """扫描已持久化但尚未完成处理的到期决策事件并重新投递到内存队列。"""
        if self._list_pending_events is None:
            return 0

        events = await self._list_pending_events()
        enqueued = 0
        for event in events:
            if self._put_decision_if_not_queued(event):
                enqueued += 1
        if enqueued:
            logger.info("Recovered %d pending memory decision events", enqueued)
        return enqueued

    async def run_forever(self) -> None:
        """后台任务：启动时恢复待处理事件并持续消费队列。"""
        if self._handler is None:
            raise RuntimeError("CacheBus handler must be registered before starting")
        if self._running:
            raise RuntimeError("CacheBus consumer is already running")
        if self._save_event is not None and (
            self._list_pending_events is None or self._fail_event is None
        ):
            raise RuntimeError("Persistent CacheBus requires recovery and failure callbacks")

        # stop() 可能在新建的 task 获得执行机会前调用，不能在此撤销停止状态。
        self._running = not self._stop_event.is_set()
        loop = asyncio.get_running_loop()
        next_recovery_at = 0.0

        try:
            while self._running or not self._queue.empty():
                if self._running and self._list_pending_events is not None:
                    now = loop.time()
                    if now >= next_recovery_at:
                        try:
                            await self.recover_pending()
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            logger.exception("Failed to recover pending memory decision events")
                        next_recovery_at = loop.time() + self._recovery_interval_seconds

                wait_timeout = min(0.5, self._recovery_interval_seconds)
                try:
                    if not self._running:
                        event = self._queue.get_nowait()
                    else:
                        event = await asyncio.wait_for(
                            self._queue.get(),
                            timeout=wait_timeout,
                        )
                except (asyncio.TimeoutError, asyncio.QueueEmpty):
                    if not self._running:
                        break
                    continue

                try:
                    await self._dispatch(event)
                finally:
                    if isinstance(event, MemoryDecisionEvent):
                        self._queued_event_ids.discard(event.event_id)
                    self._queue.task_done()
        finally:
            self._running = False

    async def drain(self, timeout: float = 5.0) -> bool:
        """有界等待当前内存队列中的事件处理完毕。"""
        try:
            await asyncio.wait_for(self._queue.join(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def stop(self) -> None:
        """停止继续拉取恢复任务；队列中已接收的事件将尝试排空。"""
        self._running = False
        self._stop_event.set()

    def _put_decision_if_not_queued(self, event: MemoryDecisionEvent) -> bool:
        if event.event_id in self._queued_event_ids:
            return False
        self._queued_event_ids.add(event.event_id)
        self._queue.put_nowait(event)
        return True

    async def _dispatch(self, event: CacheEvent) -> None:
        assert self._handler is not None

        if isinstance(event, MemoryDecisionEvent):
            await self._dispatch_decision(event)
            return

        event_desc = getattr(event, "conversation_id", None) or type(event).__name__
        for attempt in (1, 2):
            try:
                await self._handler(event)
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                if attempt == 1:
                    logger.warning("缓存写入首次失败，重试中: %s", event_desc)
                    await asyncio.sleep(1.0)
                else:
                    logger.exception("缓存写入最终失败: %s", event_desc)

    async def _dispatch_decision(self, event: MemoryDecisionEvent) -> None:
        assert self._handler is not None

        try:
            await self._handler(event)
        except asyncio.CancelledError:
            raise
        except (ValueError, TypeError) as exc:
            logger.error(
                "Memory decision rejected as non-retryable: event_id=%s error=%s",
                event.event_id,
                exc,
            )
            await self._record_failure(event.event_id, str(exc), retryable=False)
        except aiosqlite.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", None)
            retryable = (
                code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                if isinstance(code, int)
                else str(exc).lower() in {
                    "database is locked", "database table is locked", "database is busy",
                }
            )
            logger.warning(
                "Memory decision DB failure: event_id=%s retryable=%s error=%s",
                event.event_id,
                retryable,
                exc,
            )
            await self._record_failure(event.event_id, str(exc), retryable=retryable)
        except Exception as exc:
            logger.exception(
                "Memory decision execution failed: event_id=%s",
                event.event_id,
            )
            # 未知编程错误、约束错误不能通过盲目重放自行修复。
            await self._record_failure(event.event_id, str(exc), retryable=False)

    async def _record_failure(
        self,
        event_id: str,
        error: str,
        *,
        retryable: bool,
    ) -> None:
        if self._fail_event is None:
            return
        try:
            await self._fail_event(event_id, error, retryable=retryable)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Failed to persist decision failure state: event_id=%s",
                event_id,
            )
