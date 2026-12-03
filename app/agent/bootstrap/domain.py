"""Layer 2 — 领域层：注册插件工具，构建记忆服务、上下文构建器、任务路由器。"""

from __future__ import annotations

from app.agent.llm.provider import MessageBuilder
from app.agent.context.context import ReactContextUpdater, FixTskContextBuilder, MainTaskContextBuilder
from app.agent.plugin.base import PluginRegistry
from app.agent.plugin.loader import load_plugins
from app.agent.services.conversation import ConversationService
from app.agent.services.experiment_query import ExperimentQueryService
from app.agent.tools.context import ToolContext
from app.agent.tools.tool_registry import ToolRegistry
from app.agent.memory.memory import MemoryService, build_memory_service
from app.agent.bootstrap.infra import InfraRuntime
from app.agent.memory.retry import MemoryRetryService
from app.agent.llm.response_validator import LLMResponseValidator
from app.agent.services.workspace import WorkSpaceService
from app.agent.services.file_upload import UploadFileService
from app.agent.services.attachments import AttachmentService
from app.agent.tools.tool_section import ToolSection
from app.agent.llm.reponse_format_repair import ResponseFormatRepairer
from app.agent.looping.ports import AgentWorkerConfig, LLMConfig
from app.agent.sandbox.base import SandboxConfig
from app.agent.sandbox.factory import create_sandbox
from app.agent.tools.sandbox_tools import SandboxToolManager
from app.agent.mcp import MCPClientManager, load_mcp_config

import logging


logger = logging.getLogger(__name__)


class DomainRuntime:
    """领域层产物。"""

    __slots__ = (
        "tools",
        "provider",
        "memory_service",
        "memory_retry_service",
        "react_context",
        "context",
        "fix_task_context",
        "conversation_service",
        "experiment_query",
        "training_diagnosis",
        "control_service",
        "approval_service",
        "response_format_repairer",
        "tool_selection",
        "work_config",
        "sandbox_manager",
        "mcp_manager",
        "attachment_service",
    )

    def __init__(
        self,
        tools: ToolRegistry,
        provider:MessageBuilder,
        memory_service: MemoryService,
        memory_retry_service:MemoryRetryService,
        react_context: ReactContextUpdater,
        context:MainTaskContextBuilder,
        fix_task_context: FixTskContextBuilder,
        conversation_service: ConversationService,
        experiment_query: ExperimentQueryService,
        response_format_repairer: ResponseFormatRepairer,
        tool_selection: ToolSection,
        work_config:AgentWorkerConfig,
        sandbox_manager:SandboxToolManager,
        mcp_manager:MCPClientManager | None = None,
        attachment_service: AttachmentService | None = None,
    ):
        self.tools = tools
        self.provider = provider
        self.memory_service = memory_service
        self.memory_retry_service = memory_retry_service
        self.react_context = react_context
        self.context = context
        self.fix_task_context = fix_task_context
        self.conversation_service = conversation_service
        self.experiment_query = experiment_query
        self.response_format_repairer = response_format_repairer
        self.tool_selection = tool_selection
        self.work_config = work_config
        self.sandbox_manager = sandbox_manager
        self.mcp_manager = mcp_manager
        self.attachment_service = attachment_service



    async def close(self):
        try:
            if self.mcp_manager is not None:
                await self.mcp_manager.aclose()
        finally:
            await self.sandbox_manager.aclose()



async def build_domain(infra: "InfraRuntime") -> DomainRuntime:
    mcp_config = load_mcp_config(getattr(infra.settings, "mcp_config_file", None))
    experiment_query = ExperimentQueryService(
        experiments=infra.store.experiment,
    )
    workspace = WorkSpaceService(workspace_repo=infra.store.workspace)

    upload_service = UploadFileService(attachment=infra.store.attachment)

    memory_service = build_memory_service(
        memory_repo=infra.store.memory,
        embedding=infra.embedding,
        vector_store=infra.vector_store,
        with_keyword_index=True,
    )
    if memory_service.keyword_index is not None:
        await memory_service.keyword_index.build()

    await memory_service.init_service()

    react_context = ReactContextUpdater(
        infra.provider
    )

    context = MainTaskContextBuilder(
        memory_service=memory_service,
        provider=infra.provider,
    )

    fix_task_context = FixTskContextBuilder(
        infra.provider,
    )

    memory_retry_service = MemoryRetryService(
        memory_repo=infra.store.memory,
        vector_store=memory_service.vector_store,
        embedding=infra.embedding,
    )

    validator = LLMResponseValidator()

    response_format_repairer = ResponseFormatRepairer(infra.provider,validator=validator,max_attempts=2)

    sandbox_config = SandboxConfig(
        backend=infra.settings.backend,
        image=infra.settings.image,
        cpu_limit=infra.settings.cpu_limit,
        memory_limit=infra.settings.memory_limit,
        writable_cache_mounts=infra.settings.writable_cache_mounts,
        network_enabled=infra.settings.network_enabled,
    )

    sandbox_manager = SandboxToolManager(
        factory=lambda: create_sandbox(sandbox_config),
        config=sandbox_config,
    )

    tool_ctx = ToolContext(
        workspace_dir=infra.settings.workspace_dir,
        experiment_query=experiment_query,
        workspace_service=workspace,
        upload_service=upload_service,
        sandbox_manager=sandbox_manager
    )

    tools = ToolRegistry(ctx=tool_ctx)
    mcp_manager = MCPClientManager(mcp_config, tools)

    tool_selection = ToolSection(
        tools=tools,
        provider=infra.provider,
        extra_tool_names=mcp_manager.tool_names,
    )
    for plugin in load_plugins():
        try:
            plugin.register(PluginRegistry(tools=tools))
            logger.info("已加载插件: %s", plugin.name)
        except Exception:
            logger.exception("插件 %s 注册失败，已跳过", plugin.name)

    worker_config = AgentWorkerConfig(
        llm=LLMConfig(
            model=infra.settings.model,
            light_model=infra.settings.light_model or "",
            max_iterations=infra.settings.max_iterations,
            max_tokens=infra.settings.max_tokens,
        ),
    )

    conversation_service = ConversationService(infra.store.conversations)
    runtime = DomainRuntime(
        tools=tools,
        provider=infra.provider,
        memory_service=memory_service,
        memory_retry_service=memory_retry_service,
        react_context=react_context,
        context=context,
        fix_task_context=fix_task_context,
        conversation_service=conversation_service,
        attachment_service=AttachmentService(
            infra.store.attachment, workspace, conversation_service, infra.settings.workspace_dir,
        ),
        experiment_query=experiment_query,
        response_format_repairer=response_format_repairer,
        tool_selection=tool_selection,
        work_config=worker_config,
        sandbox_manager=sandbox_manager,
        mcp_manager=mcp_manager,
    )
    try:
        await mcp_manager.start()
    except BaseException:
        await runtime.close()
        raise
    return runtime
