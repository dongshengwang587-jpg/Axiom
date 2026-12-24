from __future__ import annotations

import asyncio
from pathlib import Path

from app.agent.bus.queue import MessageBus
from app.agent.context import RunContext
from app.agent.plugin.base import PluginRegistry
from app.agent.plugin.builtin import create_builtin_plugin
from app.agent.services.conversation import ConversationService
from app.agent.services.workspace import WorkSpaceService
from app.agent.store.sqlstore.attachment_store import AttachmentStore
from app.agent.store.sqlstore.conversation_store import ConversationStore
from app.agent.store.sqlstore.workspace_store import WorkspaceStore
from app.agent.tools.context import ToolContext
from app.agent.tools.file_tools import GetCurrentWorkspaceTool
from app.agent.tools.tool_registry import ToolRegistry
from app.backend.web.service.conversations import WebChatService


def test_builtin_plugin_only_exposes_get_current_workspace() -> None:
    registry = ToolRegistry(ToolContext("", None))  # type: ignore[arg-type]
    create_builtin_plugin().register(PluginRegistry(tools=registry))
    names = {schema["name"] for schema in registry.tool_schemas}

    assert "get_current_workspace" in names
    assert "create_workspace" not in names
    assert "delete_current_workspace" not in names
    assert "list_workspaces" not in names
    assert "Upload_file" not in names
    assert "create_experiment" not in names


def test_workspace_auto_created_and_cleaned_when_empty_without_attachments(
    tmp_path: Path,
) -> None:
    asyncio.run(_test_workspace_lifecycle(tmp_path))


async def _test_workspace_lifecycle(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    workspace_root = tmp_path / "workspaces"

    conv_store = ConversationStore(db_path)
    ws_store = WorkspaceStore(db_path)
    att_store = AttachmentStore(db_path)
    await conv_store.init_db()
    await ws_store.init_db()
    await att_store.init_db()

    try:
        ws_service = WorkSpaceService(ws_store, workspace_dir=workspace_root)
        conv_service = ConversationService(
            conv_store,
            workspace_service=ws_service,
            attachment_repo=att_store,
        )

        # 1. 新建会话 A（无消息、无附件）→ 自动创建工作区
        conv_a = await conv_service.get_or_create(None, "空会话A")
        ws_a = await ws_service.query_workspace(conv_a.id)
        assert isinstance(ws_a, dict)
        ws_a_path = Path(ws_a["workspace_path"])
        assert ws_a_path.is_dir()
        assert (ws_a_path / "log").is_dir()

        # GetCurrentWorkspaceTool 可正确查询工作区路径
        tool_ctx = ToolContext(
            workspace_dir=str(workspace_root),
            workspace_service=ws_service,
        )
        res = await GetCurrentWorkspaceTool().execute(
            tool_ctx, RunContext(), conversation_id=conv_a.id
        )
        assert res["当前会话工作区绝对地址为"] == str(ws_a_path)

        # 2. 新建会话 B（有消息）→ 切换离开后工作区应保留
        conv_b = await conv_service.get_or_create(None, "有消息会话B")
        await conv_service.add_message(conv_b.id, "user", "你好")
        ws_b = await ws_service.query_workspace(conv_b.id)
        assert isinstance(ws_b, dict)
        ws_b_path = Path(ws_b["workspace_path"])
        assert ws_b_path.is_dir()

        # 3. 新建会话 C（无消息但有附件）→ 切换离开后工作区应保留
        conv_c = await conv_service.get_or_create(None, "有附件会话C")
        ws_c = await ws_service.query_workspace(conv_c.id)
        assert isinstance(ws_c, dict)
        ws_c_path = Path(ws_c["workspace_path"])
        await att_store.create_attachment(
            conv_c.id, "train.py", str(ws_c_path / "train.py"), "ready", 128
        )

        # 4. Web 端切换到 conv_b（触发清理除 conv_b 外的空会话工作区）
        bus = MessageBus()
        web_chat = WebChatService(bus, conv_service)
        await web_chat.list_messages(conv_b.id)

        # A 无消息且无附件 → 工作区目录与记录被删除，但会话记录仍保留
        assert not ws_a_path.exists()
        assert await ws_service.query_workspace(conv_a.id) is None
        assert await conv_store.get_conversation(conv_a.id) is not None

        # B 有消息 → 工作区保留
        assert ws_b_path.is_dir()
        assert await ws_service.query_workspace(conv_b.id) is not None

        # C 无消息但有附件 → 工作区保留
        assert ws_c_path.is_dir()
        assert await ws_service.query_workspace(conv_c.id) is not None
    finally:
        await att_store.close()
        await ws_store.close()
        await conv_store.close()
