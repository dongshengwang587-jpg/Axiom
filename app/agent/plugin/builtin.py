"""插件注册中心"""

from app.agent.plugin.tool_plugin import ToolPlugin
from app.agent.tools.file_tools import file_tool
from app.agent.tools.web_search import get_web_search_tools
from app.agent.tools.sandbox_tools import get_sandbox_tools

BUILTIN_TOOL_PROVIDERS = (
    file_tool,
    get_web_search_tools,
    get_sandbox_tools,
)


def create_builtin_plugin() -> ToolPlugin:
    return ToolPlugin(
        name="builtin_tools",
        tool_providers=BUILTIN_TOOL_PROVIDERS,
    )