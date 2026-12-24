"""与 SDK 解耦的 MCP 客户端异常。"""


class MCPClientError(RuntimeError):
    """MCP 管理、协议或连接错误。"""


class MCPConnectionError(MCPClientError):
    """Server 未连接或连接失败。"""


class MCPRequestTimeout(MCPClientError):
    """调用超时；远端操作可能已生效，不应自动重放。"""


class MCPToolUnavailable(MCPClientError):
    """工具已删除、重新发现或属于旧连接。"""
