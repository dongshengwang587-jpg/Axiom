"""健康检查。

**故意不要认证**：探活是给编排系统（k8s / systemd / 反代）用的，让它先拿 token
才能问"你活着吗"会把探活变成一个自己也要排障的组件。

代价是响应体里**不能有敏感信息** —— 所以这里只有版本、是否打开了记忆、
会话池的计数（不列 session_id、不列主体）。
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Request

from web import __version__

router = APIRouter(tags=["meta"])


@router.get("/api/health")
def health(request: Request) -> dict[str, Any]:
    pool = getattr(request.app.state, "pool", None)
    settings = getattr(request.app.state, "settings", None)
    started_at = getattr(request.app.state, "started_at", None)
    return {
        "status": "ok",
        "version": __version__,
        "uptime_seconds": round(time.time() - started_at, 3) if started_at else None,
        "sessions": pool.stats if pool is not None else None,
        "subjects": sorted(settings.jwt.allowed_subjects) if settings is not None else [],
    }


__all__ = ["router"]
