"""``POST /api/chat``（SSE）与 ``POST /api/chat/permission``（暂停续跑）。

## 一段回合的完整时序

```
路线程                        工作线程（anyio.to_thread）
--------------------------------┌--------------------------------
run_turn()                       │
  └─ async with handle.lock      │
       装 stream/tool handler    │
       await arun_user_turn()  ──┼─→ AgentLoop 跑起来
                                 │     ChatStreamEvent ─┐
   emit(WebEvent) ←──────────────┼──── ToolExecutionEvent─┘（同步回调）
       queue.put_nowait          │
  ← asyncio.Queue ───────────────┘
       sse_frame() → HTTP
```

关键点：内核回调发生在**工作线程**里，所以 ``emit`` 必须走
``loop.call_soon_threadsafe``（见 ``web/sse.py``）。

## 三个容易写错的约束

1. **handler 的装卸必须在会话锁之内。**
   ``stream_event_handler`` 是 runner 上的单槽属性。如果在锁外装（比如在路由里装），
   两个并发请求会互相顶掉对方的回调 —— 表现是"A 的回合事件被推到了 B 的连接上"。
2. **``handle.lock`` 在 ``run_turn`` 里获取，不在路由里获取。**
   路由里只做 ``locked()`` 的快速判定（给人一个明确的 409）。真正的互斥靠锁，
   这样"检查-获取"之间的窗口只会导致**排队**，不会导致交错。
3. **客户端断开要取消回合。**
   否则用户关掉页面后，那个回合还会继续烧 provider 额度、继续改工作区。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from firstcoder.observability import log_event
from web.deps import resolve_identity_or_error
from web.events import TurnEventAdapter, WebEvent, error_event
from web.quota import tokens_from_response
from web.sessions import (
    SessionHandle,
    SessionOwnershipError,
    SessionPoolError,
    is_valid_session_id,
)
from web.tasks.title_generator import maybe_generate_title
from web.sse import (
    PING_INTERVAL_SECONDS,
    ping_frame,
    sentinel_emitter,
    sse_frame,
    sse_response_headers,
    thread_safe_emitter,
)

router = APIRouter(tags=["chat"])

#: 客户端断开后，等回合收尾的上限（秒）。
#:
#: 取 20 是因为收尾可能包含一次"写情节记忆"的 LLM 调用（内核给它 10 秒预算），
#: 加上工具的收尾时间留一倍余量。超时就放手（任务继续在后台跑完），
#: 但**不取消**它 —— 半途掐掉一个正在写文件的回合比多等一会儿危险得多。
DISCONNECT_GRACE_SECONDS = 20.0

#: 单条消息的长度上限（字符）。100K 远大于正常输入，只用来挡住误贴整个文件。
MAX_MESSAGE_CHARS = 100_000


class ChatRequestBody(BaseModel):
    """``POST /api/chat`` 的请求体。"""

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    #: 不传则由服务端生成新会话；传了就必须是合法形状（防止路径穿越）。
    session_id: str | None = Field(default=None, min_length=1, max_length=128)


class PermissionBody(BaseModel):
    """``POST /api/chat/permission`` 的请求体。"""

    session_id: str = Field(min_length=1, max_length=128)
    #: ``done`` / ``permission_requested`` 帧里带回来的那个 id。
    request_id: str = Field(min_length=1, max_length=256)
    #: 选项 id（``allow_once`` / ``deny`` / ...），取值来自内核枚举。
    answer: str = Field(min_length=1, max_length=256)


# --------------------------------------------------------------------------- #
# 组装 SSE 响应
# --------------------------------------------------------------------------- #


def _error_stream(error: HTTPException) -> StreamingResponse:
    """把认证/校验失败**同时**表达成"HTTP 状态码"和"一帧 SSE error"。

    为什么两者都要：``/api/chat`` 是 SSE 端点，用 ``EventSource`` 那类客户端时
    读不到响应体（只能读到 ``event:`` 流），但用 ``fetch``/``curl`` 时状态码才是
    最直接的信号。只给其中一种，总有一类客户端会看到"什么都没有"。
    """

    detail = error.detail if isinstance(error.detail, dict) else {"error": str(error.detail)}
    frame = sse_frame(
        error_event(
            str(detail.get("error", "error")),
            stage="auth",
            error_type=str(detail.get("reason")) if detail.get("reason") else None,
        )
    )

    async def generate():
        yield frame

    headers = sse_response_headers()
    if error.headers:
        headers.update(error.headers)
    return StreamingResponse(
        generate(),
        status_code=error.status_code,
        media_type="text/event-stream",
        headers=headers,
    )


def _turn_stream(request: Request, handle: SessionHandle, *, action: Callable[[], Any]) -> StreamingResponse:
    """把一次 ``await action()`` 变成一条 SSE 流。"""

    settings = request.app.state.settings
    runner = handle.runner
    loop = asyncio.get_running_loop()
    queue: "asyncio.Queue[WebEvent | None]" = asyncio.Queue()
    emit = thread_safe_emitter(loop, queue)
    emit_sentinel = sentinel_emitter(loop, queue)
    adapter = TurnEventAdapter(preview_chars=settings.preview_chars, runner=runner)

    def on_stream_event(event: Any) -> None:
        # 适配层出问题**绝不能**把异常抛回内核：那会污染正在跑的回合，
        # 而它只是个"把事件翻译成 JSON"的旁路。
        try:
            for item in adapter.feed_stream(event):
                emit(item)
        except Exception as exc:  # noqa: BLE001
            log_event("web.event.stream_failed", level=logging.WARNING, error=f"{type(exc).__name__}: {exc}")

    def on_tool_event(event: Any) -> None:
        try:
            for item in adapter.feed_tool(event):
                emit(item)
        except Exception as exc:  # noqa: BLE001
            log_event("web.event.tool_failed", level=logging.WARNING, error=f"{type(exc).__name__}: {exc}")

    async def run_turn() -> None:
        try:
            async with handle.lock:
                # ---- 两层锁：先本地（进程内互斥），后 Redis（跨进程互斥）---- #
                # 顺序固定：本地锁是"同进程不并行"的必要条件；先拿它可以避免
                # "持着 Redis 锁干等本地锁"，那会让 Redis 锁的 TTL 被无意义地消耗。
                # Redis 缺席时（降级 1 的反面）本地锁独自兜底。
                redis_lock = await _acquire_redis_lock(request, handle.session_id)
                if redis_lock is DeniedLock:
                    emit(
                        error_event(
                            "session busy", stage="lock", error_type="CHAT_SESSION_LOCKED"
                        )
                    )
                try:
                    handle.turn_count += 1
                    handle.touch()
                    previous_stream = getattr(runner, "stream_event_handler", None)
                    previous_tool = getattr(runner, "tool_event_handler", None)
                    runner.stream_event_handler = on_stream_event
                    runner.tool_event_handler = on_tool_event
                    try:
                        response = await action()
                    finally:
                        # 与 TUI 同款：回合内替换、回合末还原。放在锁内是为了
                        # "还原"与"下一个回合的安装"之间不会插进第三个回合。
                        runner.stream_event_handler = previous_stream
                        runner.tool_event_handler = previous_tool
                    for item in adapter.flush_pending_tool_calls():
                        emit(item)
                    emit(adapter.build_done(response, runner))
                    # 用量记账：放在 ``_turn_stream`` 里而不是 ``chat`` 里，因为
                    # **两条路径**都会走到（发消息、权限恢复后继续），两者都真实
                    # 烧了 token。不记的话每日 token 配额永远不会触发 —— 那就
                    # 不是"配额"，只是一段读起来像配额的死代码。
                    await _record_turn_usage(request, handle, response)
                    # 标题生成：回合结束后台跑（fire-and-forget，失败不影响流）。
                    # 放在锁内 emit done 之后 —— 此时本回合消息已完整落内存视图。
                    with contextlib.suppress(Exception):
                        asyncio.create_task(maybe_generate_title(request, handle))
                finally:
                    await _release_redis_lock(redis_lock)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 任何回合失败都要变成一帧而不是断流
            log_event(
                "web.turn.failed",
                level=logging.ERROR,
                session_id=handle.session_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            emit(
                error_event(
                    _friendly_error(exc),
                    stage="turn",
                    error_type=_error_code(exc),
                )
            )
        finally:
            emit_sentinel()

    task = asyncio.create_task(run_turn())

    async def frames():
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=PING_INTERVAL_SECONDS)
                except (asyncio.TimeoutError, TimeoutError):
                    # 长推理 / 长工具期间的保活（客户端会忽略注释帧）。
                    yield ping_frame()
                    continue
                if item is None:
                    break
                yield sse_frame(item)
        finally:
            if not task.done():
                with contextlib.suppress(Exception):
                    runner.cancel_current_turn()
            # 等回合把资源放开。``shield`` 保证超时不会连带取消任务本身。
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(task), timeout=DISCONNECT_GRACE_SECONDS)

    return StreamingResponse(frames(), media_type="text/event-stream", headers=sse_response_headers())


def _require_new_session_id(raw: str | None) -> str | None:
    """校验客户端给的 ``session_id``。形状不对直接 400（而不是让它去拼路径）。"""

    if raw is None:
        return None
    candidate = raw.strip()
    if not candidate:
        return None
    if not is_valid_session_id(candidate):
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_session_id", "reason": "bad_format"},
        )
    return candidate


# --------------------------------------------------------------------------- #
# 端点
# --------------------------------------------------------------------------- #


@router.post("/api/chat")
async def chat(payload: ChatRequestBody, request: Request):
    """跑一轮对话，以 SSE 流式返回。"""

    identity, error = resolve_identity_or_error(request)
    if error is not None:
        return _error_stream(error)
    assert identity is not None

    session_id = _require_new_session_id(payload.session_id)
    pool = request.app.state.pool
    try:
        handle = await pool.get_or_create(session_id, identity=identity)
    except SessionOwnershipError as exc:
        # 会话存在但不属于当前身份 —— 对外就是"不存在"（不泄露它属于谁）
        log_event("web.session.ownership_denied", session_id=session_id, subject=identity.subject)
        return _error_stream(
            HTTPException(status_code=404, detail={"error": "unknown_session", "reason": "not_found"})
        )
    except SessionPoolError as exc:
        log_event("web.session.build_failed", level=logging.ERROR, error=str(exc))
        return _error_stream(
            HTTPException(status_code=500, detail={"error": "session_unavailable", "reason": "build_failed"})
        )

    quota = getattr(request.app.state, "quota", None)
    if quota is not None:
        decision = await quota.check_chat(str(identity.user_id))
        if not decision.allowed:
            return _error_stream(
                HTTPException(
                    status_code=429,
                    detail={
                        "error": "quota_exceeded",
                        "reason": "rate_or_quota",
                        "retry_after": decision.retry_after,
                    },
                )
            )

    evicted = await pool.enforce_capacity(protect=handle.session_id)
    if evicted:
        log_event("web.session.evicted", sessions=evicted, remaining=pool.stats["sessions"])

    if handle.lock.locked():
        # 刻意用 409 而不是排队：SSE 端点上"排队"意味着客户端拿到一个迟迟不吐字节的
        # 连接，看起来像卡死。让调用方明确知道"这个会话上还有一个回合在跑"更有用。
        raise HTTPException(
            status_code=409,
            detail={"error": "session_busy", "session_id": handle.session_id, "reason": "turn_in_flight"},
        )

    log_event(
        "web.chat.accepted",
        session_id=handle.session_id,
        subject=identity.subject,
        message_chars=len(payload.message),
        resumed_session=handle.meta.get("resumed"),
    )
    return _turn_stream(
        request,
        handle,
        action=lambda: handle.runner.arun_user_turn(payload.message),
    )


@router.post("/api/chat/permission")
async def chat_permission(payload: PermissionBody, request: Request):
    """回答上一轮停下来的权限确认，续跑**同一轮**。

    这个端点会让工具**真的执行**，所以取会话必须走 ``get_owned``：裸 ``pool.get``
    是进程内共享字典的无校验查找，任何登录用户拿到别人的 ``session_id`` 就能读到
    并代替对方回答（2026-09-26 审查发现的跨租户越权）。
    """

    identity, error = resolve_identity_or_error(request)
    if error is not None:
        return _error_stream(error)
    assert identity is not None

    if not is_valid_session_id(payload.session_id):
        raise HTTPException(status_code=400, detail={"error": "invalid_session_id", "reason": "bad_format"})

    pool = request.app.state.pool
    try:
        handle = pool.get_owned(payload.session_id, identity=identity)
    except SessionOwnershipError as exc:
        # 别人的会话：对外与"不存在"同形 404（不泄露存在性），但服务端留审计痕迹。
        log_event(
            "web.session.ownership_denied",
            level=logging.WARNING,
            session_id=payload.session_id,
            subject=identity.subject,
            endpoint="chat.permission",
        )
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown_session", "reason": "not_found"},
        ) from exc
    if handle is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown_session", "reason": "not_pooled"},
        )

    pending = handle.runner.sync_pending_input_from_current_session()
    if pending is None:
        raise HTTPException(
            status_code=409,
            detail={"error": "no_pending_input", "reason": "turn_not_paused"},
        )

    expected_id = str(getattr(pending, "id", "") or "")
    if expected_id and payload.request_id != expected_id:
        # 不静默接受：错误的 request_id 会让内核在一个不存在的暂停点上续跑，
        # 而报错信息会指向内核深处。
        #
        # 但**不能**把期望值回给调用方 —— 那等于把"续跑这一轮所需的凭证"直接递出
        # 去（2026-09-26 审查）：先发一个错的、读到正确答案、再发一次就成了。
        # 调用方该做的是回列表页重读当前暂停点，而不是拿到答案再重试。
        raise HTTPException(
            status_code=409,
            detail={"error": "request_id_mismatch", "reason": "stale_request"},
        )

    if handle.lock.locked():
        raise HTTPException(
            status_code=409,
            detail={"error": "session_busy", "session_id": handle.session_id, "reason": "turn_in_flight"},
        )

    log_event(
        "web.chat.permission_answered",
        session_id=handle.session_id,
        subject=identity.subject,
        request_id=expected_id,
        answer=payload.answer,
    )
    return _turn_stream(
        request,
        handle,
        action=lambda: handle.runner.aresume_with_user_input(payload.request_id, payload.answer),
    )


__all__ = ["MAX_MESSAGE_CHARS", "PermissionBody", "ChatRequestBody", "router"]

#: Redis 锁被拒的哨兵（与"没有 Redis"区分开：后者是 None）
DeniedLock = object()


async def _record_turn_usage(request: Any, handle: SessionHandle, response: Any) -> None:
    """把这一回合的 token 用量记进每日配额。

    键的维度必须与 :meth:`UsageQuota.check_chat` 读的一致：两者都用
    ``handle.owner_user_id``（= ``str(identity.user_id)``），否则记账与检查
    落在两个键上，配额依然是死的。

    ``record_tokens`` 自身对 ``redis is None``、``tokens <= 0`` 以及任何异常
    都是"只记日志不抛"，所以这里不需要再包一层 try —— 记账失败绝不能
    把一帧正常的 ``done`` 变成错误。
    """

    quota = getattr(request.app.state, "quota", None)
    if quota is None:
        return
    await quota.record_tokens(handle.owner_user_id, tokens_from_response(response))


async def _acquire_redis_lock(request: Any, session_id: str) -> Any:
    """拿 Redis 会话锁；没有 Redis 返回 None，拿不到返回 ``DeniedLock``。"""

    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        return None
    from web.locks import SessionLock, SessionLockDenied

    lock = SessionLock(redis)
    request_id = getattr(getattr(request, "state", None), "request_id", "unknown")
    try:
        return await lock.acquire(session_id, request_id)
    except SessionLockDenied as error:
        log_event(
            "web.lock.denied",
            session_id=session_id,
            reason=error.reason,
        )
        return DeniedLock


async def _release_redis_lock(acquired: Any) -> None:
    if acquired is None or acquired is DeniedLock:
        return
    try:
        await acquired.release()
    except Exception as error:  # noqa: BLE001 - 释放失败不拖垮回合
        log_event("web.lock.release_failed", error=f"{type(error).__name__}: {error}")

#: Provider / 内核异常 → 面向前端的错误码与"是否值得重试"。
_RETRYABLE_HINTS = (
    "timeout",
    "timed out",
    "rate limit",
    "rate_limit",
    "429",
    "503",
    "502",
    "connection",
    "temporarily",
)


def _error_code(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}".lower()
    if "rate limit" in text or "429" in text:
        return "CHAT_PROVIDER_RATE_LIMITED"
    if "timeout" in text or "timed out" in text:
        return "CHAT_PROVIDER_TIMEOUT"
    if "connection" in text or "502" in text or "503" in text:
        return "CHAT_PROVIDER_UNAVAILABLE"
    return "CHAT_TURN_FAILED"


def _friendly_error(exc: BaseException) -> str:
    """对外一句话（不泄露栈与密钥），并明确告诉前端能不能重试。"""

    code = _error_code(exc)
    retryable = any(hint in f"{type(exc).__name__}: {exc}".lower() for hint in _RETRYABLE_HINTS)
    base = {
        "CHAT_PROVIDER_RATE_LIMITED": "模型服务限流了",
        "CHAT_PROVIDER_TIMEOUT": "模型服务超时",
        "CHAT_PROVIDER_UNAVAILABLE": "模型服务暂时不可用",
        "CHAT_TURN_FAILED": "这一轮执行失败",
    }[code]
    return f"{base}（{'可重试' if retryable else '请检查输入后重试'}）"

