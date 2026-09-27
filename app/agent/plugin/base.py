from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.tools.tool_registry import ToolRegistry


class PluginRegistry:
    """插件回调入口。每个插件通过此对象向主系统注册能力。"""

    def __init__(self, tools: ToolRegistry | None = None) -> None:
        self._tools = tools

    def register_tools(self, tools: list) -> None:
        """注册工具实例列表。"""
        if self._tools is not None:
            self._tools.register_all(tools)


class Plugin(ABC):
    """所有插件必须实现的基类。"""

    @property
    @abstractmethod
    def name(self) -> str:
        """插件唯一标识，建议用 Python 包名风格，如 ``experiment_tools``。"""

    @abstractmethod
    def register(self, registry: PluginRegistry) -> None:
        """实现插件注册逻辑。"""

    def shutdown(self) -> None:
        """插件清理钩子，默认无操作。子类可覆盖。"""