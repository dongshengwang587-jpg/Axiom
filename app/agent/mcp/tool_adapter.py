"""复用 ToolRegistry 的校验、审批、执行记录和状态推送。"""
from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
from typing import Any

from jsonschema import Draft202012Validator

from app.agent.context import RunContext
from app.agent.mcp.model import Permission
from app.agent.mcp.tool_discovery import DiscoveredTool, exposed_name
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext


class MCPToolAdapter(Tool):
    _skip_tool_validation = True
    inject_conversation_id = False

    def __init__(
        self, server_id: str, definition: DiscoveredTool, permission: Permission,
        invoke: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    ) -> None:
        self.name = exposed_name(server_id, definition.name)
        self.description = f"[MCP Server: {server_id}] {definition.description}"
        self.parameters = copy.deepcopy(definition.parameters)
        self.permission = permission
        self.metadata = {"name": self.name, "server_id": server_id, "remote_name": definition.name}
        self._invoke = invoke

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return [error.message for error in Draft202012Validator(self.parameters).iter_errors(params)]

    async def execute(
        self, ctx: ToolContext, run_context: RunContext, **kwargs: Any,
    ) -> dict[str, Any]:
        return await self._invoke(kwargs)

    def execution_error(self, data: Any) -> str | None:
        if isinstance(data, dict) and data.get("isError") is True:
            texts = [item.get("text", "") for item in data.get("content", [])
                     if item.get("type") == "text"]
            return "\n".join(texts) or "MCP 工具返回 isError=true"
        return None
