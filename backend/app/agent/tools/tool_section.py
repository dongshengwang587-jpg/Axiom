"""工具选择器"""

from typing import Any
from collections.abc import Callable

from app.agent.tools.tool_registry import ToolRegistry
from app.agent.llm.provider import MessageBuilder

tools_names = {
    "main_task_tools_names":[
    "Read_file","write_file","get_directory_tree","get_current_workspace",
    "web_search",
    "CreateSandbox","DeleteSandbox","run_sandbox_command","SandboxStatus",
    ],
}

class ToolSection:
    def __init__(self,tools:ToolRegistry, provider:MessageBuilder,
                 extra_tool_names: Callable[[str], list[str]] | None = None):
        self.tools = tools
        self.provider = provider
        self.tools_names: dict[str, list[str]] = tools_names
        self.extra_tool_names = extra_tool_names

    def tool_select(self, agent_names: str) -> list[dict[str, Any]]:
        tool_names = list(self.tools_names[agent_names])
        if self.extra_tool_names is not None:
            tool_names.extend(self.extra_tool_names(agent_names))
        tool_schemas = self.tools.get_tool_schemas(tool_names)
        tools = self.provider.format_tools(tool_schemas)
        return tools
