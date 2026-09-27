"""外部 MCP Server 的配置及公开状态。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

Permission = Literal["read_only", "control"]
AgentRole = Literal["main_task_tools_names", "repair_task_tools_names"]
ConnectionState = Literal["disconnected", "connecting", "ready", "closing", "error"]


class MCPServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
    transport: Literal["stdio", "streamable_http"]
    enabled: bool = True
    required: bool = False
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    cwd: Path | None = None
    env: dict[str, str] = Field(default_factory=dict, repr=False)
    env_from: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict, repr=False)
    headers_from_env: dict[str, str] = Field(default_factory=dict)
    connect_timeout: float = Field(default=15, gt=0, le=300)
    request_timeout: float = Field(default=60, gt=0, le=3600)
    close_timeout: float = Field(default=10, gt=0, le=60)
    allowed_tools: list[str] | None = None
    tool_permissions: dict[str, Permission] = Field(default_factory=dict)
    roles: list[AgentRole] = Field(default_factory=lambda: ["main_task_tools_names"])

    @model_validator(mode="after")
    def validate_transport(self) -> MCPServerConfig:
        if self.transport == "stdio":
            if not self.command or not self.command.strip():
                raise ValueError("stdio Server 必须配置 command")
            if self.url or self.headers or self.headers_from_env:
                raise ValueError("stdio Server 不接受 HTTP 配置")
            if self.cwd is not None and not self.cwd.is_absolute():
                raise ValueError("cwd 必须为绝对路径")
        else:
            address = urlsplit(self.url or "")
            if address.scheme not in {"http", "https"} or not address.hostname:
                raise ValueError("streamable_http Server 必须配置有效 HTTP(S) URL")
            if address.username or address.password or address.fragment:
                raise ValueError("URL 不接受用户密码或 fragment；认证信息请通过 headers 配置")
            if self.command or self.args or self.cwd or self.env or self.env_from:
                raise ValueError("HTTP Server 不接受进程启动配置")
        return self


class MCPConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    servers: list[MCPServerConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_ids(self) -> MCPConfig:
        ids = [server.id for server in self.servers]
        if len(ids) != len(set(ids)):
            raise ValueError("MCP Server id 不能重复")
        return self


def load_mcp_config(path: str | Path | None) -> MCPConfig:
    if path is None:
        return MCPConfig()
    return MCPConfig.model_validate_json(Path(path).read_text(encoding="utf-8-sig"))


@dataclass(frozen=True)
class MCPServerStatus:
    server_id: str
    state: ConnectionState
    tool_count: int
    error: str | None = None
