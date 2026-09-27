"""独立任务持有连接，保证 SDK 上下文在同一任务内进入和退出。"""
from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from app.agent.mcp.errors import MCPClientError, MCPConnectionError, MCPRequestTimeout
from app.agent.mcp.model import ConnectionState, MCPServerConfig

T = TypeVar("T")

if TYPE_CHECKING:
    from mcp.types import CallToolResult, ListToolsResult


class MCPSession(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult: ...


class MCPClient(Protocol):
    session: MCPSession

    async def list_tools(self, *, cursor: str | None, cache_mode: str) -> ListToolsResult: ...


ClientFactory = Callable[[MCPServerConfig], AbstractAsyncContextManager[MCPClient]]


def _error_summary(exc: Exception) -> str:
    """只显示异常类别和协议错误码，避免底层消息包含认证信息。"""
    if isinstance(exc, BaseExceptionGroup):
        return "; ".join(_error_summary(e) for e in exc.exceptions if isinstance(e, Exception))
    if isinstance(exc, MCPClientError):
        return str(exc)
    code = getattr(exc, "code", None)
    status = getattr(getattr(exc, "response", None), "status_code", None)
    suffix = f", HTTP {status}" if isinstance(status, int) else ""
    if isinstance(code, int):
        suffix += f", code={code}"
    if isinstance(exc, OSError) and exc.errno is not None:
        suffix += f", errno={exc.errno}"
    return type(exc).__name__ + suffix


def _transport_failed(exc: Exception) -> bool:
    import anyio
    import httpx2
    from mcp.shared.exceptions import MCPError
    from mcp.types import CONNECTION_CLOSED

    if isinstance(exc, BaseExceptionGroup):
        return any(_transport_failed(e) for e in exc.exceptions if isinstance(e, Exception))
    return isinstance(exc, (
        OSError, anyio.BrokenResourceError, anyio.ClosedResourceError, anyio.EndOfStream,
        httpx2.RequestError, httpx2.HTTPStatusError,
    )) or (isinstance(exc, MCPError) and exc.code == CONNECTION_CLOSED)


def _environment_values(mapping: dict[str, str]) -> dict[str, str]:
    values = {}
    for key, variable in mapping.items():
        if variable not in os.environ:
            raise MCPConnectionError(f"缺少 MCP 配置所引用的环境变量：{variable}")
        values[key] = os.environ[variable]
    return values


@asynccontextmanager
async def open_client(config: MCPServerConfig) -> AsyncIterator[MCPClient]:
    # 未启用 MCP 时不加载 SDK 及其传输依赖。
    from mcp import Client, StdioServerParameters

    if config.transport == "stdio":
        parameters = StdioServerParameters(
            command=config.command, args=config.args, cwd=config.cwd,
            env={**config.env, **_environment_values(config.env_from)},
        )
        async with Client(parameters, read_timeout_seconds=config.request_timeout) as client:
            yield client
    else:
        # SDK 2.3 使用 httpx2，不能传入 httpx.AsyncClient。
        import httpx2
        from mcp.client.streamable_http import streamable_http_client

        headers = {**config.headers, **_environment_values(config.headers_from_env)}
        async with httpx2.AsyncClient(
            headers=headers, timeout=config.request_timeout, follow_redirects=False,
        ) as http_client:
            transport = streamable_http_client(config.url, http_client=http_client)
            async with Client(transport, read_timeout_seconds=config.request_timeout) as client:
                yield client


class MCPConnection:
    def __init__(self, config: MCPServerConfig, client_factory: ClientFactory = open_client) -> None:
        self.config = config
        self.state: ConnectionState = "disconnected"
        self.error: str | None = None
        self._client_factory = client_factory
        self._client: MCPClient | None = None
        self._owner: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._ready = asyncio.Event()
        self._calls: set[asyncio.Task[Any]] = set()

    async def connect(self) -> None:
        if self.state == "ready":
            return
        await self.close()
        self.state, self.error = "connecting", None
        self._stop, self._ready = asyncio.Event(), asyncio.Event()
        self._owner = asyncio.create_task(self._serve(), name=f"mcp:{self.config.id}")
        try:
            await asyncio.wait_for(self._ready.wait(), self.config.connect_timeout)
            if self.state != "ready":
                raise MCPConnectionError(self.error or f"MCP {self.config.id} 连接失败")
        except BaseException as exc:
            await self.close()
            if isinstance(exc, asyncio.CancelledError):
                raise
            self.state = "error"
            if isinstance(exc, TimeoutError):
                self.error = f"MCP {self.config.id} 连接初始化超时"
            self.error = self.error or f"MCP {self.config.id} 连接失败"
            raise MCPConnectionError(self.error) from exc

    async def _serve(self) -> None:
        try:
            async with self._client_factory(self.config) as client:
                self._client = client
                self.state = "ready"
                self._ready.set()
                try:
                    await self._stop.wait()
                finally:
                    self._client = None
                    calls = list(self._calls)
                    for task in calls:
                        task.cancel()
                    await asyncio.gather(*calls, return_exceptions=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error = f"MCP {self.config.id} 连接异常（{_error_summary(exc)}）"
            self.state = "error"
        finally:
            self._client = None
            if self.state != "error":
                self.state = "disconnected"
            self._ready.set()

    async def request(self, operation: Callable[[MCPClient], Awaitable[T]]) -> T:
        if self.state != "ready" or self._client is None:
            raise MCPConnectionError(f"MCP {self.config.id} 未连接，请显式重新连接")
        task = asyncio.create_task(operation(self._client))
        self._calls.add(task)
        try:
            return await asyncio.wait_for(task, self.config.request_timeout)
        except TimeoutError:
            raise MCPRequestTimeout(
                f"MCP {self.config.id} 请求超时；远端操作可能已生效，未自动重试"
            ) from None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = f"MCP {self.config.id} 请求失败（{_error_summary(exc)}）；未自动重试"
            if _transport_failed(exc):
                self.state, self.error = "error", message
                self._stop.set()
            raise MCPClientError(
                message
            ) from None  # ToolRegistry 会记录 traceback，不能带出含认证信息的原始异常。
        finally:
            self._calls.discard(task)

    async def close(self) -> None:
        owner = self._owner
        if owner is None:
            return
        if not owner.done():
            self.state = "closing"
            self._stop.set()
            if not self._ready.is_set():
                owner.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(owner), self.config.close_timeout)
            except TimeoutError:
                owner.cancel()
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    owner.cancel()
                    await asyncio.gather(owner, return_exceptions=True)
                    raise
        await asyncio.gather(owner, return_exceptions=True)
        self._owner = None
        self.state = "disconnected"
