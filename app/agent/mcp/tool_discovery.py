"""发现、校验远端工具；权限由本地配置决定。"""
from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from app.agent.mcp.connection_manager import MCPConnection
from app.agent.mcp.errors import MCPClientError


@dataclass(frozen=True)
class DiscoveredTool:
    name: str
    description: str
    parameters: dict[str, Any]


def exposed_name(server_id: str, tool_name: str) -> str:
    identity = f"{server_id}/{tool_name}"
    prefix = re.sub(r"[^a-zA-Z0-9_-]", "_", identity)[:42]
    return f"mcp_{prefix}_{hashlib.sha256(identity.encode()).hexdigest()[:16]}"


def _check_references(value: Any) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"$ref", "$dynamicRef"} and (
                not isinstance(child, str) or not child.startswith("#")
            ):
                raise MCPClientError("MCP 工具 Schema 仅支持本地引用")
            _check_references(child)
    elif isinstance(value, list):
        for child in value:
            _check_references(child)


async def discover_tools(connection: MCPConnection) -> list[DiscoveredTool]:
    cursor = None
    cursors: set[str] = set()
    names: set[str] = set()
    found = []
    for _ in range(100):
        page = await connection.request(
            lambda client: client.list_tools(cursor=cursor, cache_mode="refresh")
        )
        for tool in page.tools:
            if not tool.name or tool.name in names:
                raise MCPClientError("MCP Server 返回空工具名或重复工具名")
            names.add(tool.name)
            allowed = connection.config.allowed_tools
            if allowed is not None and tool.name not in allowed:
                continue
            schema = copy.deepcopy(tool.input_schema)
            Draft202012Validator.check_schema(schema)
            if schema.get("type") != "object":
                raise MCPClientError("MCP 工具参数 Schema 顶层必须为 object")
            _check_references(schema)
            found.append(DiscoveredTool(tool.name, tool.description or tool.name, schema))
        cursor = page.next_cursor
        if cursor is None:
            return found
        if cursor in cursors:
            raise MCPClientError("MCP 工具分页游标重复")
        cursors.add(cursor)
    raise MCPClientError("MCP 工具分页超过 100 页")
