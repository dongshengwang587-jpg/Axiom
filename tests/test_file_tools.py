import asyncio
import os
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app.agent.plugin.base import PluginRegistry
from app.agent.plugin.builtin import create_builtin_plugin
from app.agent.tools.context import ToolContext
from app.agent.tools.tool_registry import ToolRegistry
from context import RunContext


@pytest.fixture
def ctx(tmp_path: Path) -> ToolContext:
    workspace = Path("D:\\Pycharm\\TrainPilot\\tests\\workspace")
    workspace.mkdir(exist_ok=True)
    service = Mock()
    service.query_workspace = AsyncMock(return_value={
        "conversation_id": "session-1",
        "workspace_name": "workspace",
        "workspace_path": str(workspace),
    })
    return ToolContext(
        workspace_dir="dir",experiment_query=Mock(),workspace_service=service,
        upload_service=Mock(),sandbox_manager=Mock(),repair_orchestrator_factory=Mock(),
    )


def test_plugin_write_append_and_read(ctx: ToolContext, tmp_path: Path) -> None:
    registry = ToolRegistry(ctx, Mock())
    create_builtin_plugin().register(PluginRegistry(tools=registry))
    actual_names = {schema["name"] for schema in registry.tool_schemas}
    # 1.测试工具是否齐全
    assert {"Read_file", "write_file","Upload_file","Upload_status_query_tool","Upload_path_query","get_directory_tree"}.issubset(actual_names)

    async def exercise() -> None:
        for text in ("我是中国人", "\n追加内容"):
            result = await registry.execute(
                "write_file", {"file_address": "nested/a.txt", "content": "   "}, RunContext(

                ),conversation_id="session-1"
            )
            print(result)
        #     print(result)
        #     assert result.output["success"] is True
        #     assert "nested/a.txt" in result.output["data"]
        # result = await registry.execute("Read_file", {"file_address": "nested/a.txt"}, RunContext(),conversation_id="session-1")
        # assert result.output == {"success": True, "data": "我是中国人\r\n追加内容"}

    asyncio.run(exercise())
    # assert (tmp_path / "workspace/nested/a.txt").read_text(encoding="utf-8") == "我是中国人\n追加内容"
    # ctx.workspace_service.query_workspace.assert_awaited_with("session-1")

#
#
# def test_write_accepts_in_workspace_absolute_path(ctx: ToolContext, tmp_path: Path) -> None:
#     target = tmp_path / "workspace/a.txt"
#     asyncio.run(Write_File_tool().execute(ctx, file_address=str(target), content="text"))
#     assert target.read_text(encoding="utf-8") == "text"
#
#
# @pytest.mark.parametrize("write", [False, True])
# def test_rejects_parent_escape(ctx: ToolContext, tmp_path: Path, write: bool) -> None:
#     outside = tmp_path / "outside.txt"
#     outside.write_text("unchanged", encoding="utf-8")
#     tool = Write_File_tool() if write else Read_File_tool()
#     args = {"file_address": "../outside.txt", "content": "bad"} if write else {"filename": "../outside.txt"}
#     with pytest.raises(PermissionError, match="Path escapes sandbox"):
#         asyncio.run(tool.execute(ctx, **args))
#     assert outside.read_text(encoding="utf-8") == "unchanged"
#
#
# def test_absolute_path_rules(ctx: ToolContext, tmp_path: Path) -> None:
#     with pytest.raises(PermissionError):
#         asyncio.run(Write_File_tool().execute(ctx, file_address=str(tmp_path / "outside.txt"), content="bad"))
#     with pytest.raises(ValueError):
#         asyncio.run(Read_File_tool().execute(ctx, filename=str(tmp_path / "workspace/a.txt")))
#
#
# @pytest.mark.parametrize("write", [False, True])
# def test_rejects_directory(ctx: ToolContext, write: bool) -> None:
#     tool = Write_File_tool() if write else Read_File_tool()
#     args = {"file_address": ".", "content": "bad"} if write else {"filename": "."}
#     with pytest.raises(IsADirectoryError):
#         asyncio.run(tool.execute(ctx, **args))
#
#
# def test_missing_read_file(ctx: ToolContext) -> None:
#     with pytest.raises(FileNotFoundError):
#         asyncio.run(Read_File_tool().execute(ctx, filename="missing.txt"))
#
#
# @pytest.mark.parametrize("case", ["no_session", "none", "multiple", "foreign", "missing_root"])
# def test_workspace_validation(ctx: ToolContext, tmp_path: Path, case: str) -> None:
#     from dataclasses import replace
#
#     rows = ctx.workspace_service.query_workspace.return_value
#     if case == "no_session":
#         ctx = replace(ctx, conversation_id=None)
#     elif case == "none":
#         ctx.workspace_service.query_workspace.return_value = []
#     elif case == "multiple":
#         ctx.workspace_service.query_workspace.return_value = rows * 2
#     elif case == "foreign":
#         rows[0]["conversation_id"] = "other-session"
#     else:
#         rows[0]["workspace_path"] = str(tmp_path / "missing")
#     with pytest.raises((ValueError, PermissionError, NotADirectoryError)):
#         asyncio.run(Write_File_tool().execute(ctx, file_address="a.txt", content="bad"))
#     assert not (tmp_path / "workspace/a.txt").exists()
#
#
# def test_registry_reports_write_failure(ctx: ToolContext) -> None:
#     registry = ToolRegistry(ctx, Mock())
#     registry.register(Write_File_tool())
#     with patch.object(Path, "open", side_effect=OSError("disk failure")):
#         result = asyncio.run(registry.execute(
#             "Write_file", {"file_address": "a.txt", "content": "text"}, "session-1"
#         ))
#     assert result.output == {"success": False, "error": "disk failure"}
#
#
# @pytest.mark.parametrize("args", [{"file_address": "a.txt"}, {"content": "text"},
#                                   {"file_address": "a.txt", "content": 123}])
# def test_registry_rejects_invalid_arguments(ctx: ToolContext, args: dict) -> None:
#     registry = ToolRegistry(ctx, Mock())
#     registry.register(Write_File_tool())
#     result = asyncio.run(registry.execute("Write_file", args, "session-1"))
#     assert result.output["success"] is False
#     ctx.workspace_service.query_workspace.assert_not_awaited()
