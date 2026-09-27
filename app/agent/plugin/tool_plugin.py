from app.agent.plugin.base import Plugin


class ToolPlugin(Plugin):

    def __init__(self, name, tool_providers):
        self._name = name
        self.tool_providers = tool_providers

    @property
    def name(self) -> str:
        return self._name

    def register(self, registry):
        for provider in self.tool_providers:
            registry.register_tools(provider())