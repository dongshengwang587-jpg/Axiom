"""会话持久化接口（PG 投影为读模型，JSONL 仍是唯一真相）。

## 三条纪律

1. **读的是 PG 投影**：列表/详情/分页全走 ``SessionRepository`` / ``MessageRepository``
   （user_id 强制注入）。不再重放 JSONL —— 那是 O(文件大小)，一个 180MB 的历史
   会话就能把服务拖住（阶段 1 的旧实现正是这么做的）。
2. **读前兜底增量投影**：列表与详情在读之前，把该用户工作区里 ``sessions/*.jsonl``
   的**新增行**投影进 PG（水位之内跳过），保证"刚写完的回合"立刻可见。
   投影失败只记 WARN，不阻断读（读模型落后于真相是可接受的，读不到才不可接受）。
3. **分页键是 ``seq``**：``created_at`` 只有秒级精度，翻页会重复/漏条（决策 0-2）。

> ``>100 条只加载最近 50`` 这条规则**不在服务端做魔法**：接口如实返回
> ``message_count`` 与 ``advisory``，由前端决定一次拉完还是上滚分页。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from firstcoder.db.engine import session_scope_on
from firstcoder.observability import log_event
from web.auth.jwt import Identity
from web.db.projection import CONTENT_LIMIT, JsonlProjector, ensure_session_row
from web.db.session import web_session_factory
from web.deps import require_identity
from web.repositories import MessageRepository, SessionRepository
from web.sessions import (
    SessionPool,
    existing_session_ids,
    is_valid_session_id,
    new_session_id,
)

logger = logging.getLogger("firstcoder.web.routes.sessions")

router = APIRouter(prefix="/api/sessions", tags=["sessions"])

#: 旧字段 ``disk`` 最多返回多少条（避免把几万个文件名塞进一个响应）
MAX_DISK_SESSIONS = 200

#: 一次最多返回多少条消息（用户 spec：>100 条时前端只拉最近 50）
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
#: 超过这个消息数就提示"会话过长，建议新建"
TOO_LONG_THRESHOLD = 1000


def _too_long(count: int) -> dict[str, Any]:
    if count <= TOO_LONG_THRESHOLD:
        return {"too_long": False}
    return {
        "too_long": True,
        "reason": f"会话已有 {count} 条消息，建议新建会话（继续累积会影响检索与压缩效果）",
    }


def _sessions_dir(request: Request, identity: Identity) -> Path:
    """该用户工作区下的 sessions 目录（dev 主体是扁平根）。"""

    pool: SessionPool = request.app.state.pool
    project_root, data_root = pool.paths_for(identity.user_id)
    return Path(data_root) / "sessions"


async def _refresh_projection(request: Request, identity: Identity) -> None:
    """读前兜底：把新增行投影进 PG。失败只记 WARN。"""

    directory = _sessions_dir(request, identity)
    if not directory.is_dir():
        return
    async def owner() -> uuid.UUID:
        return identity.user_id

    factory = web_session_factory(request)
    # 归属者 = 请求者：TUI 遗留（dev 主体读扁平根）归 dev 用户，
    # 注册用户读自己的 workspace —— 两种都用同一条规则，不会张冠李戴。
    projector = JsonlProjector(factory, local_user_id=owner)
    try:
        await projector.project_all(directory)
    except Exception as error:  # noqa: BLE001 - 读模型落后可接受，读不到才不可接受
        logger.warning(
            "web.sessions.projection_failed error=%s", type(error).__name__
        )
        log_event(
            "web.sessions.projection_failed",
            user_id=str(identity.user_id),
            error=f"{type(error).__name__}: {error}",
        )


@router.get("")
async def list_sessions(
    request: Request,
    identity: Identity = Depends(require_identity),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """会话列表 = 池内（活的）+ PG 投影（含已重启/已驱逐的）。

    PG 部分是**尽力而为**：投影失败只记 WARN，列表仍返回池内部分 ——
    读模型落后于真相可接受，读不到才不可接受。
    """

    pool: SessionPool = request.app.state.pool
    settings = request.app.state.settings

    projected: list[dict[str, Any]] = []
    try:
        await _refresh_projection(request, identity)
        async with session_scope_on(web_session_factory(request)) as session:
            repo = SessionRepository(session, identity.user_id)
            rows = await repo.all(repo.list_recent(limit=limit, offset=offset))
            projected = [
                {
                    "session_id": row.external_id,
                    "title": row.title,
                    "message_count": int(row.message_count or 0),
                    "last_activity_at": row.last_activity_at.isoformat() if row.last_activity_at else None,
                    "projected_lines": int(row.projected_lines or 0),
                    "pooled": pool.get(row.external_id) is not None,
                }
                for row in rows
            ]
    except Exception as error:  # noqa: BLE001 - 见 docstring
        logger.warning("web.sessions.list_projection_failed error=%s", type(error).__name__)

    return {
        "subject": identity.subject,
        "max_sessions": settings.max_sessions,
        # 池子是**进程内共享字典**：必须按身份收窄后再返回。
        # 曾经直接回 `pool.snapshot()`（含**每一个**会话的 session_id 与
        # owner_subject），于是任何登录用户都能拿到别人的会话 id，再配合
        # /api/chat/permission 就能代替对方批准工具执行（2026-09-26 审查）。
        "pool": pool.snapshot_for(identity),
        "stats": pool.stats_for(identity),
        "disk": existing_session_ids(_sessions_dir(request, identity))[:MAX_DISK_SESSIONS],
        "limit": limit,
        "offset": offset,
        "sessions": projected,
    }


@router.post("")
def create_session(
    request: Request,
    identity: Identity = Depends(require_identity),
) -> dict[str, Any]:
    """分配一个新会话 id（**不**立即建内核 app —— 首次发消息时才组装）。

    幂等性由调用方给的 ``client_id`` 保证：同一个 client_id 重复提交会得到同一个
    session_id（见 ``web/idempotency``，本批未启用持久化幂等表，故仅作透传键）。
    """

    sid = new_session_id()
    # 登记分配：会话是懒组装的（首次发消息才建内核 app），在那之前池子里
    # 没有句柄、PG 里没有投影行 —— messages 端点靠这份登记区分"没开始的
    # 空会话"（返回空页）和"不存在的会话"（404，不泄露存在性）。
    allocations = getattr(request.app.state, "session_allocations", None)
    if allocations is not None:
        allocations[sid] = str(identity.user_id)
    return {"session_id": sid, "owner": identity.subject}


async def _lookup_title(request: Request, identity: Identity, session_id: str) -> str | None:
    """尽力而为地查 PG 投影里的会话标题（任何失败都按"没有"处理）。

    detail 的 title 只服务顶栏显示；池内会话内存视图里没有标题（标题只活在
    投影里，由 ``web/tasks/title_generator`` 写入），所以这里轻查一次 PG。
    """

    try:
        async with session_scope_on(web_session_factory(request)) as session:
            repo = SessionRepository(session, identity.user_id)
            row = await repo.first(repo.get_by_external(session_id))
            return row.title if row is not None else None
    except Exception:  # noqa: BLE001 - 锦上添花的字段，不能拖垮 detail
        return None


@router.get("/{session_id}")
async def get_session(
    session_id: str,
    request: Request,
    identity: Identity = Depends(require_identity),
) -> dict[str, Any]:
    """会话详情。

    **池内**会话直接读内存视图（真相就在那里，且是 O(消息数)）；
    **非池内**（重启过 / 被驱逐）才读 PG 投影 —— 这正是"服务重启后会话还在"的读路径。
    """

    if not is_valid_session_id(session_id):
        raise HTTPException(status_code=404, detail={"error": "unknown_session", "reason": "bad_format"})

    pool: SessionPool = request.app.state.pool
    handle = pool.get(session_id)
    # 池内也必须校验归属：池子是进程内共享字典，不校验等于"猜到 id 就能看"
    if handle is not None and handle.owner_user_id != str(identity.user_id):
        handle = None
    if handle is not None:
        view = handle.runner.current_session.rebuild_view()
        messages = list(getattr(view, "messages", []) or [])
        count = len(messages)
        return {
            "session_id": session_id,
            "pooled": True,
            "busy": handle.busy,
            "owner_subject": handle.owner_subject,
            "turns": handle.turn_count,
            "message_count": count,
            "part_count": _count_parts(messages),
            "idle_seconds": handle.snapshot()["idle_seconds"],
            "build_seconds": handle.meta.get("build_seconds"),
            "resumed": handle.meta.get("resumed"),
            "advisory": _too_long(count),
            "title": await _lookup_title(request, identity, session_id),
        }

    # 已分配（创建过但还没发首条消息）的会话：没有池句柄也没有投影行，
    # 但对它的主人来说这是一个"空会话"而不是 404（与 messages 的三层读对齐）。
    allocations = getattr(request.app.state, "session_allocations", {})
    if allocations.get(session_id) == str(identity.user_id):
        return {
            "session_id": session_id,
            "pooled": False,
            "busy": False,
            "turns": 0,
            "message_count": 0,
            "advisory": _too_long(0),
            "source": "not_started",
            "title": None,  # 还没投影行，自然也没有标题
        }

    await _refresh_projection(request, identity)
    async with session_scope_on(web_session_factory(request)) as session:
        repo = SessionRepository(session, identity.user_id)
        row = await repo.first(repo.get_by_external(session_id))
        if row is None:
            path = _sessions_dir(request, identity) / f"{session_id}.jsonl"
            if not path.is_file():
                raise HTTPException(
                    status_code=404, detail={"error": "unknown_session", "reason": "not_found"}
                )
            return {
                "session_id": session_id,
                "pooled": False,
                "busy": False,
                "turns": None,
                "message_count": None,
                "jsonl_bytes": path.stat().st_size,
                "note": "会话尚未投影（投影失败或刚写入）",
            }
        count = int(row.message_count or 0)
        return {
            "session_id": row.external_id,
            "pooled": False,
            "busy": False,
            "turns": None,
            "message_count": count,
            "projected_lines": int(row.projected_lines or 0),
            "last_activity_at": row.last_activity_at.isoformat() if row.last_activity_at else None,
            "advisory": _too_long(count),
            "title": row.title,
        }


@router.get("/{session_id}/messages")
async def list_messages(
    session_id: str,
    request: Request,
    identity: Identity = Depends(require_identity),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    before: str | None = Query(None, description="上一页最早一条的 external_id"),
) -> dict[str, Any]:
    """按 ``seq`` 翻页。``before`` 为空表示取最近一页。"""

    if not is_valid_session_id(session_id):
        raise HTTPException(status_code=404, detail={"error": "unknown_session", "reason": "bad_format"})

    # ---- 池内会话直接读内存视图 ---- #
    # 新建的会话在第一轮结束前**没有任何投影行**，走 PG 会 404，前端刚发的
    # 消息就"消失"了（2026-09-22 实测）。真相在池子的内存视图里，直接给。
    pool: SessionPool = request.app.state.pool
    handle = pool.get(session_id)
    if handle is None:
        # 没句柄但**本用户**登记过分配 → 刚建还没说过话的空会话
        allocations = getattr(request.app.state, "session_allocations", None)
        if allocations is not None and allocations.get(session_id) == str(identity.user_id):
            return {
                "session_id": session_id,
                "messages": [],
                "limit": limit,
                "has_more": False,
                "next_before": None,
                "message_count": 0,
                "advisory": False,
                "source": "not_started",
            }
    if handle is not None and handle.owner_user_id == str(identity.user_id):
        view = handle.runner.current_session.rebuild_view()
        messages = list(getattr(view, "messages", []) or [])
        items = [
            {
                "id": f"mem-{index}",
                "role": _message_role(message),
                "content": _message_content(message),
                "seq": index,
                # 以前这里恒为 None，前端算不出历史里的工具耗时；内核消息本身带
                # ISO 时间戳，直接透出去就能和投影路径同口径展示。
                "created_at": getattr(message, "created_at", None) or None,
            }
            for index, message in enumerate(messages)
        ]
        page_slice = items[-limit:] if before is None else items
        return {
            "session_id": session_id,
            "messages": page_slice,
            "limit": limit,
            "has_more": False,
            "next_before": None,
            "message_count": len(items),
            "advisory": _too_long(len(items)),
            "source": "memory",
        }

    await _refresh_projection(request, identity)
    async with session_scope_on(web_session_factory(request)) as session:
        # owner 校验：会话不属于该用户就是 404（不泄露"它存在"）
        sessions = SessionRepository(session, identity.user_id)
        row = await sessions.first(sessions.get_by_external(session_id))
        if row is None:
            raise HTTPException(status_code=404, detail={"error": "unknown_session", "reason": "not_found"})

        repo = MessageRepository(session, identity.user_id)
        page = (
            await repo.page_before(session_id, before, limit=limit)
            if before
            else await repo.recent_page(session_id, limit=limit)
        )
        items = [
            {
                "id": message.external_id,
                "role": message.role,
                "content": message.content,
                "seq": message.seq,
                "created_at": message.created_at.isoformat() if message.created_at else None,
            }
            for message in page.items
        ]
        count = int(row.message_count or 0)
        return {
            "session_id": session_id,
            "messages": items,
            "limit": limit,
            "has_more": page.has_more,
            "next_before": page.next_before,
            "message_count": count,
            "advisory": _too_long(count),
        }


@router.delete("/{session_id}")
async def delete_session(
    session_id: str,
    request: Request,
    identity: Identity = Depends(require_identity),
) -> dict[str, Any]:
    """软删（``deleted_at``）。物理清理由 ``web.maintain cleanup-sessions`` 定时做。

    只删 PG 投影**不加锁不动 JSONL**：真相仍留在磁盘，30 天内可恢复。
    """

    if not is_valid_session_id(session_id):
        raise HTTPException(status_code=404, detail={"error": "unknown_session", "reason": "bad_format"})

    if await _soft_delete(request, identity, session_id):
        return {"session_id": session_id, "deleted": True}

    # 投影行还没建（投影是懒的）：删前补一次**增量投影**，让"聊过但还没被读过"
    # 的会话（列表/详情都没拉过）也能删。见 _soft_delete 的说明。
    await _refresh_projection(request, identity)
    if await _soft_delete(request, identity, session_id):
        return {"session_id": session_id, "deleted": True}

    raise HTTPException(status_code=404, detail={"error": "unknown_session", "reason": "not_found"})


async def _soft_delete(request: Request, identity: Identity, session_id: str) -> bool:
    """软删投影行，返回"确实删到一行"。

    行不存在时返回 ``False`` —— 但**行不存在 ≠ 会话不存在**：投影是懒的，只有读过
    列表/详情才会建行。2026-09-26 实测：刚聊完就删（还没人读过列表）会收到一个
    撒谎的 404；对"刚建好还没聊"的会话（只在 ``session_allocations`` 里）也一样。

    所以这里分三步兜底：

    1. 直接软删（正常路径：行已存在）；
    2. 调用方补一次增量投影后再删（覆盖"聊过但没人读过列表"）；
    3. 仍无行但**本进程的分配登记里有这个会话**（新建、还没发过消息）→ 用
       :func:`web.db.projection.ensure_session_row` 建出行再删 —— 必须留下
       ``deleted_at``，否则下次投影会把它变回"未删除"，用户会看到删掉的会话复活。
    """

    async with session_scope_on(web_session_factory(request)) as session:
        repo = SessionRepository(session, identity.user_id)
        affected = await repo.soft_delete(session_id)
        if affected:
            return True
        if not _is_allocated(request, identity, session_id):
            return False
        await ensure_session_row(session, identity.user_id, session_id)
        return bool(await repo.soft_delete(session_id))


def _is_allocated(request: Request, identity: Identity, session_id: str) -> bool:
    """这个会话是否属于该用户、且本进程见过它（新建会话都登记在这里）。

    刻意只认**分配登记**，不认磁盘：磁盘上有 JSONL 的情况第 2 步的增量投影
    已经处理了；这里管的是"刚建好、还没有 JSONL"的空会话。
    """

    allocations = getattr(request.app.state, "session_allocations", None) or {}
    return allocations.get(session_id) == str(identity.user_id)


__all__ = ["DEFAULT_LIMIT", "MAX_DISK_SESSIONS", "MAX_LIMIT", "TOO_LONG_THRESHOLD", "router"]


def _count_parts(messages: list[Any]) -> int:
    total = 0
    for message in messages:
        parts = getattr(message, "parts", None)
        if parts:
            total += len(parts)
            continue
        # ``rebuild_view`` 的 message 也可能是"role + content"的简化形状，
        # 那就算 1 个 part —— 不要让一个观察接口因为形状差异而 500。
        total += 1
    return total

def _is_user_message(message: Any) -> bool:
    return _message_role(message) == "user"


def _message_role(message: Any) -> str:
    """内核消息的 role → 前端认的四种角色。

    以前这里只有 ``user`` / ``assistant`` 两档，导致**池内会话的工具结果被当成
    assistant 正文**（刷新页面后工具卡消失、变成一段奇怪的文本）。投影路径本来
    就有 ``tool`` 这一档，内存视图也必须给出来，否则两条历史路径的渲染结果必然
    不一致。
    """

    role = getattr(message, "role", None)
    name = (getattr(role, "name", None) or str(role or "")).strip().lower()
    for candidate in ("user", "assistant", "tool", "system_meta"):
        if name == candidate:
            return candidate
    if "user" in name:
        return "user"
    if "tool" in name:
        return "tool"
    return "assistant"


def _part_kind(part: Any) -> str:
    kind = getattr(part, "kind", None)
    return (getattr(kind, "name", None) or str(kind or "")).strip().lower()


def _json_safe(value: Any) -> Any:
    """只放行 JSON 原生类型；其余退化成字符串，避免一条消息毒化整个响应。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


def _message_content(message: Any) -> dict[str, Any]:
    """内存消息 → 与 PG 投影同构的 ``{text, truncated, parts}``。

    投影层（``web/db/projection.py::_summarize_parts``）给的是什么形状，这里就给
    什么形状 —— 前端只写一套解析。差别只有一处、而且是**内存视图更全**：
    ``tool_call`` 的 ``arguments`` 在 PG 投影里被丢掉了（只留 kind/chars），
    这里能带上，所以池内会话的工具卡还能显示参数。
    """

    parts = getattr(message, "parts", None) or []
    texts: list[str] = []
    summary: list[dict[str, Any]] = []
    for part in parts:
        kind = _part_kind(part)
        content = str(getattr(part, "content", "") or "")
        meta = getattr(part, "metadata", None) or {}
        entry: dict[str, Any] = {"kind": kind, "chars": len(content)}
        if kind == "tool_result":
            texts.append(content)
            if meta.get("tool_name"):
                entry["tool_name"] = str(meta["tool_name"])
            if "ok" in meta:
                entry["ok"] = bool(meta["ok"])
            if meta.get("archive_id"):
                entry["archive_id"] = str(meta["archive_id"])
        elif kind == "tool_call":
            if meta.get("tool_name"):
                entry["tool_name"] = str(meta["tool_name"])
            if meta.get("arguments") is not None:
                entry["arguments"] = _json_safe(meta["arguments"])
        elif kind == "text":
            texts.append(content)
        summary.append(entry)

    if not texts:
        content = getattr(message, "content", None)
        if isinstance(content, str) and content:
            texts.append(content)

    joined = "\n".join(text for text in texts if text)
    # 与投影层同一套截断口径（CONTENT_LIMIT），避免同一会话两条路径给出不同长度
    truncated = len(joined) > CONTENT_LIMIT
    return {
        "text": joined[:CONTENT_LIMIT],
        "truncated": truncated,
        "parts": summary,
    }

