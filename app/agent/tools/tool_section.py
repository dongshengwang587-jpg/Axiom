"""工具选择器"""

from typing import Any
from collections.abc import Callable

from app.agent.tools.tool_registry import ToolRegistry
from app.agent.llm.provider import MessageBuilder

tools_names = {
    "main_task_tools_names":[
    "create_experiment","list_experiments","get_training_status",
    "Read_file","write_file","Upload_file","Upload_status_query_tool","Upload_path_query","get_directory_tree",
    "repair_manager_tool",
    "list_gpus_with_sufficient_memory","list_conda_environments","list_conda_packages","start_training_in_conda","begin_verification",
    "web_search",
    "create_workspace","list_workspaces","get_current_workspace","delete_current_workspace",
    "CreateSandbox","DeleteSandbox","run_sandbox_command","SandboxStatus",
    ],
    "repair_task_tools_names":["CreateSandbox","DeleteSandbox","run_sandbox_command","SandboxStatus","web_search","Read_file"]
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
