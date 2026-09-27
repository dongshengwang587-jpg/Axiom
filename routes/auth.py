"""认证端点：send-code / register / login / refresh / logout / logout-all / me。

本模块**只做 HTTP 翻译**：校验入参形状、把 :class:`ApiError` 变成统一包络。
业务规则全在 :class:`web.auth.service.AuthService`（那里才有权碰数据库/Redis）。

为什么错误处理走全局而不是这里 try/except：``web/errors.install_error_handlers``
统一把 ``ApiError`` 翻成 ``{"error": {...}}`` 并带 ``request_id``，
两处各写一遍必然漂移。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from web.auth.jwt import Identity
from web.auth.service import AuthService
from web.deps import require_identity

router = APIRouter(prefix="/api/auth", tags=["auth"])


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


# --------------------------------------------------------------------------- #
# 入参
# --------------------------------------------------------------------------- #


class SendCodeBody(BaseModel):
    email: str
    purpose: str = "register"


class RegisterBody(BaseModel):
    email: str
    password: str
    code: str
    device_label: str | None = None


class LoginBody(BaseModel):
    email: str
    password: str
    device_label: str | None = None


class RefreshBody(BaseModel):
    refresh_token: str


class LogoutBody(BaseModel):
    refresh_token: str


class MessageBody(BaseModel):
    ok: bool
    expires_in: int | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 端点
# --------------------------------------------------------------------------- #


@router.post("/send-code", status_code=202)
async def send_code(body: SendCodeBody, request: Request) -> dict[str, Any]:
    service = get_auth_service(request)
    result = await service.send_code(
        body.email, body.purpose, request_ip=_client_ip(request)
    )
    return {"ok": True, **result}


@router.post("/register", status_code=201)
async def register(body: RegisterBody, request: Request) -> dict[str, Any]:
    service = get_auth_service(request)
    tokens = await service.register(
        body.email,
        body.password,
        body.code,
        device_label=body.device_label,
        user_agent=request.headers.get("user-agent"),
        ip=_client_ip(request),
    )
    return tokens.as_dict()


@router.post("/login")
async def login(body: LoginBody, request: Request) -> dict[str, Any]:
    service = get_auth_service(request)
    tokens = await service.login(
        body.email,
        body.password,
        device_label=body.device_label,
        user_agent=request.headers.get("user-agent"),
        ip=_client_ip(request),
    )
    return tokens.as_dict()


@router.post("/refresh")
async def refresh(body: RefreshBody, request: Request) -> dict[str, Any]:
    service = get_auth_service(request)
    return (await service.refresh(body.refresh_token)).as_dict()


@router.post("/logout")
async def logout(body: LogoutBody, request: Request) -> dict[str, Any]:
    service = get_auth_service(request)
    await service.logout(body.refresh_token)
    return {"ok": True}


@router.post("/logout-all")
async def logout_all(
    request: Request, identity: Identity = Depends(require_identity)
) -> dict[str, Any]:
    service = get_auth_service(request)
    revoked = await service.logout_all(identity.user_id)
    return {"ok": True, "revoked": revoked}


@router.get("/me")
async def me(identity: Identity = Depends(require_identity)) -> dict[str, Any]:
    """当前身份（给前端做"已登录"判断与展示用）。"""

    return {
        "subject": identity.subject,
        "user_id": str(identity.user_id),
        "describe": identity.describe(),
    }


def _client_ip(request: Request) -> str | None:
    """取客户端 IP。反向代理后面应信任 ``X-Forwarded-For`` 的第一跳。"""

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


__all__ = ["router"]


_ = uuid  # 保持导入位（后续加 client_id 幂等键时用）
