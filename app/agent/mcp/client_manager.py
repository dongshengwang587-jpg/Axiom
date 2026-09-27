"""应用级 MCP 管理入口，连接与注册工具同步更新。"""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator

from app.agent.mcp.connection_manager import ClientFactory, MCPConnection, open_client
from app.agent.mcp.errors import MCPClientError, MCPToolUnavailable
from app.agent.mcp.model import MCPConfig, MCPServerConfig, MCPServerStatus
from app.agent.mcp.tool_adapter import MCPToolAdapter
from app.agent.mcp.tool_discovery import DiscoveredTool, discover_tools
from app.agent.mcp.tool_dispatcher import dispatch_tool
from app.agent.tools.tool_registry import ToolRegistry

logger = logging.getLogger(__name__)


class MCPClientManager:
    def __init__(
        self, config: MCPConfig | None = None, registry: ToolRegistry | None = None,
        *, client_factory: ClientFactory = open_client,
    ) -> None:
        self._registry = registry
        self._factory = client_factory
        self._connections: dict[str, MCPConnection] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._tools: dict[str, list[MCPToolAdapter]] = {}
        self._definitions: dict[str, dict[str, DiscoveredTool]] = {}
        self._generations: dict[str, str] = {}
        self._closed = False
        for server in (config or MCPConfig()).servers:
            self.add_server(server)

    def add_server(self, config: MCPServerConfig) -> None:
        if self._closed:
            raise MCPClientError("MCP 管理器已经关闭")
        if config.id in self._connections:
            raise MCPClientError(f"MCP Server 已存在：{config.id}")
        self._connections[config.id] = MCPConnection(config.model_copy(deep=True), self._factory)
        self._locks[config.id] = asyncio.Lock()

    def _get(self, server_id: str) -> MCPConnection:
        try:
            return self._connections[server_id]
        except KeyError as exc:
            raise MCPClientError(f"未知 MCP Server：{server_id}") from exc

    def _clear_tools(self, server_id: str) -> None:
        if self._registry is not None:
            self._registry.replace_owned_tools(f"mcp:{server_id}", [])
        self._tools.pop(server_id, None)
        self._definitions.pop(server_id, None)
        self._generations.pop(server_id, None)

    async def _discover(self, server_id: str) -> None:
        connection = self._get(server_id)
        async with asyncio.timeout(connection.config.request_timeout):
            definitions = await discover_tools(connection)
        generation = uuid4().hex
        adapters = []
        for definition in definitions:
            async def invoke(arguments: dict[str, Any], name: str = definition.name) -> dict[str, Any]:
                return await self._call(server_id, name, arguments, generation)

            adapters.append(MCPToolAdapter(
                server_id, definition,
                connection.config.tool_permissions.get(definition.name, "control"), invoke,
            ))
        if self._registry is not None:
            self._registry.replace_owned_tools(f"mcp:{server_id}", adapters)
        self._generations[server_id] = generation
        self._definitions[server_id] = {item.name: item for item in definitions}
        self._tools[server_id] = adapters

    async def connect(self, server_id: str) -> None:
        connection = self._get(server_id)
        async with self._locks[server_id]:
            if self._closed:
                raise MCPClientError("MCP 管理器已经关闭")
            if not connection.config.enabled:
                raise MCPClientError(f"MCP {server_id} 未启用")
            if connection.state == "ready" and server_id in self._generations:
                return
            self._clear_tools(server_id)
            try:
                await connection.connect()
                await self._discover(server_id)
            except BaseException as exc:
                await connection.close()
                if isinstance(exc, asyncio.CancelledError):
                    raise
                connection.state = "error"
                connection.error = (str(exc) if isinstance(exc, MCPClientError) else
                                    f"MCP {server_id} 连接或发现工具失败（{type(exc).__name__}）")
                raise MCPClientError(connection.error) from exc

    async def refresh_tools(self, server_id: str) -> None:
        self._get(server_id)
        async with self._locks[server_id]:
            if self._closed:
                raise MCPClientError("MCP 管理器已经关闭")
            # 旧适配器可能正在等待审批，刷新时将其作废。
            self._clear_tools(server_id)
            await self._discover(server_id)

    async def disconnect(self, server_id: str) -> None:
        connection = self._get(server_id)
        async with self._locks[server_id]:
            self._clear_tools(server_id)
            await connection.close()

    async def reconnect(self, server_id: str) -> None:
        await self.disconnect(server_id)
        await self.connect(server_id)

    async def start(self) -> list[MCPServerStatus]:
        if self._closed:
            raise MCPClientError("MCP 管理器已经关闭")
        try:
            for server_id, connection in list(self._connections.items()):
                if not connection.config.enabled:
                    continue
                try:
                    await self.connect(server_id)
                except Exception:
                    if connection.config.required:
                        raise
                    logger.warning("可选 MCP Server %s 不可用，已跳过", server_id)
        except BaseException:
            await self.stop()
            raise
        return self.list_servers()

    async def stop(self) -> None:
        results = await asyncio.gather(
            *(self.disconnect(server_id) for server_id in list(self._connections)),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def aclose(self) -> None:
        self._closed = True
        await self.stop()

    def list_servers(self) -> list[MCPServerStatus]:
        return [MCPServerStatus(
            server_id, connection.state,
            len(self._tools.get(server_id, [])) if connection.state == "ready" else 0,
            connection.error,
        ) for server_id, connection in self._connections.items()]

    def tool_names(self, role: str) -> list[str]:
        return [tool.name for server_id, tools in self._tools.items()
                if self._connections[server_id].state == "ready"
                and role in self._connections[server_id].config.roles for tool in tools]

    async def _call(
        self, server_id: str, tool_name: str, arguments: dict[str, Any], generation: str,
    ) -> dict[str, Any]:
        if self._closed or self._generations.get(server_id) != generation:
            raise MCPToolUnavailable("MCP 工具连接或定义已更新，请重新选择并审批")
        definition = self._definitions[server_id].get(tool_name)
        if definition is None:
            raise MCPToolUnavailable(f"MCP 工具不可用：{tool_name}")
        Draft202012Validator(definition.parameters).validate(arguments)
        return await dispatch_tool(self._get(server_id), tool_name, arguments)
