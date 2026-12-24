"""Web 账号注册和基于 HttpOnly Cookie 的登录接口。"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.agent.services.auth import (
    MAX_PASSWORD,
    MAX_USERNAME,
    MIN_PASSWORD,
    SESSION_TTL,
    AuthService,
    InvalidRegistration,
)
from app.agent.store.sqlstore.auth_store import User, UsernameAlreadyExists
from app.entrance.web.service.service_container import BackendServices, get_services

COOKIE_NAME = "trainpilot_session"
SessionToken = Annotated[str | None, Depends(APIKeyCookie(name=COOKIE_NAME, auto_error=False))]


class AuthRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                response = await handler(request)
            except RequestValidationError:
                # 默认 422 会回显无效 input，其中可能包含密码甚至完整请求体。
                raise HTTPException(422, "请求格式错误，请检查用户名和密码") from None
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


router = APIRouter(prefix="/auth/v1", tags=["auth"], route_class=AuthRoute)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=MAX_USERNAME)
    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD)


class RegisterRequest(LoginRequest):
    password: SecretStr = Field(min_length=MIN_PASSWORD, max_length=MAX_PASSWORD)


def get_auth(services: Annotated[BackendServices, Depends(get_services)]) -> AuthService:
    if services.auth is None:
        raise HTTPException(503, "登录服务未初始化")
    return services.auth


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    summary="注册账号，成功后需登录",
    responses={409: {"description": "用户名已存在"}},
)
async def register(
    payload: RegisterRequest, auth: Annotated[AuthService, Depends(get_auth)]
) -> User:
    try:
        return await auth.create_user(payload.username, payload.password.get_secret_value())
    except UsernameAlreadyExists as exc:
        raise HTTPException(409, "用户名已存在") from exc
    except InvalidRegistration as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/login", summary="使用用户名和密码登录")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    auth: Annotated[AuthService, Depends(get_auth)],
) -> User:
    result = await auth.login(
        payload.username, payload.password.get_secret_value(), request.cookies.get(COOKIE_NAME)
    )
    if result is None:
        raise HTTPException(401, "用户名或密码错误")
    user, token = result
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_TTL,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/",
    )
    return user


@router.get("/me", summary="获取当前登录用户")
async def current_user(
    token: SessionToken, auth: Annotated[AuthService, Depends(get_auth)]
) -> User:
    user = await auth.current_user(token)
    if user is None:
        raise HTTPException(401, "未登录或登录已过期")
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="退出当前登录")
async def logout(
    response: Response, token: SessionToken, auth: Annotated[AuthService, Depends(get_auth)]
) -> None:
    await auth.logout(token)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")
