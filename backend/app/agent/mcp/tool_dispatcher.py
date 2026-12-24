"""单次远端调用，保留内容类型与错误标记。"""
from __future__ import annotations

from typing import Any

from app.agent.mcp.connection_manager import MCPConnection
from app.agent.mcp.errors import MCPClientError


async def dispatch_tool(
    connection: MCPConnection, name: str, arguments: dict[str, Any],
) -> dict[str, Any]:
    # 使用 session 避免高层 Client 自动刷新 Schema 并重发调用。
    # 变更后的操作必须重新校验和审批，不启用 sampling/elicitation 自动循环。
    result = await connection.request(
        lambda client: client.session.call_tool(name, arguments)
    )
    data = result.model_dump(mode="json", by_alias=True, exclude_none=True)
    if "content" not in data:
        raise MCPClientError("MCP Server 未返回工具执行结果")
    return data
