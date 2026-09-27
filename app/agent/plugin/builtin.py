"""插件注册中心"""

from app.agent.plugin.tool_plugin import ToolPlugin
from app.agent.tools.experiment_tools import get_experiment_tools
from app.agent.tools.file_tools import file_tool
from app.agent.tools.repair_tools import repair_manager_tool
from app.agent.tools.runtime_tools import get_gpu_use
from app.agent.tools.workspace_tools import get_workspace_tools
from app.agent.tools.web_search import get_web_search_tools
from app.agent.tools.sandbox_tools import get_sandbox_tools

BUILTIN_TOOL_PROVIDERS = (
    get_experiment_tools,
    file_tool,
    get_workspace_tools,
    get_gpu_use,
    repair_manager_tool,
    get_web_search_tools,
    get_sandbox_tools,
)


def create_builtin_plugin() -> ToolPlugin:
    return ToolPlugin(
        name="builtin_tools",
        tool_providers=BUILTIN_TOOL_PROVIDERS,
    )