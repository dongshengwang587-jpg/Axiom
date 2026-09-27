from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agent.context import RunContext
from app.plugin.base import PluginRegistry
from app.plugin.get_gpu_plugin import GetGpuPlugin
from app.tools import command_tools
from app.tools.command_tools import RunCommandTool, execute_command
from app.tools.context import ToolContext


def tool_context(root: Path) -> ToolContext:
    workspace = SimpleNamespace(query_workspace=AsyncMock(return_value={
        "conversation_id": "test-session", "workspace_path": str(root),
    }))
    return ToolContext(None, workspace, None)


def test_command_captures_output_and_nonzero_exit(tmp_path: Path) -> None:
    script = (
        "import os,sys; print(os.getcwd()); print('stdout message'); "
        "print('stderr message',file=sys.stderr); sys.exit(7)"
    )
    result = asyncio.run(RunCommandTool().execute(
        tool_context(tmp_path), RunContext(), conversation_id="test-session",
        command=[sys.executable, "-c", script], cwd=str(tmp_path),
    ))
    assert result["status"] == "failed"
    assert result["returncode"] == 7
    assert str(tmp_path) in result["stdout"]
    assert "stdout message" in result["stdout"]
    assert "stderr message" in result["stderr"]
    assert result["timed_out"] is False


def test_command_preserves_arguments_without_shell(tmp_path: Path) -> None:
    result = asyncio.run(execute_command(
        [sys.executable, "-c", "import sys; print(sys.argv[1:])", "space here", "&&", ""],
        tmp_path, 5,
    ))
    assert result["status"] == "succeeded"
    assert "['space here', '&&', '']" in result["stdout"]


@pytest.mark.parametrize("changes,error", [
    ({"command": []}, ValueError),
    ({"command": "python --version"}, ValueError),
    ({"command": ["  "]}, ValueError),
    ({"command": ["python", 42]}, ValueError),
    ({"timeout_seconds": True}, ValueError),
    ({"timeout_seconds": 601}, ValueError),
    ({"cwd": "relative/path"}, ValueError),
    ({"conda_env_name": " "}, ValueError),
])
def test_invalid_arguments(tmp_path: Path, changes: dict, error: type) -> None:
    arguments = {"command": [sys.executable, "--version"], "cwd": str(tmp_path)}
    arguments.update(changes)
    with pytest.raises(error):
        asyncio.run(RunCommandTool().execute(
            tool_context(tmp_path), RunContext(), conversation_id="test-session", **arguments,
        ))


def test_cwd_cannot_escape_workspace(tmp_path: Path) -> None:
    with pytest.raises(PermissionError):
        asyncio.run(RunCommandTool().execute(
            tool_context(tmp_path), RunContext(), conversation_id="test-session",
            command=[sys.executable, "--version"], cwd=str(tmp_path / ".."),
        ))


def test_conda_command_and_default_timeout(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CONDA_EXE", str(tmp_path / "conda.exe"))
    mock_execute = AsyncMock(return_value={"status": "succeeded"})
    monkeypatch.setattr(command_tools, "execute_command", mock_execute)
    asyncio.run(RunCommandTool().execute(
        tool_context(tmp_path), RunContext(), conversation_id="test-session",
        command=["python", "-m", "pip", "--version"], cwd=str(tmp_path),
        conda_env_name="test-env",
    ))
    mock_execute.assert_awaited_once_with(
        [str(tmp_path / "conda.exe"), "run", "--no-capture-output", "-n", "test-env",
         "python", "-m", "pip", "--version"], tmp_path.resolve(), 120,
    )


def test_large_outputs_are_drained_and_truncated(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(command_tools, "MAX_OUTPUT_BYTES", 256)
    result = asyncio.run(execute_command(
        [sys.executable, "-c", "import sys; print('o'*200000); print('e'*200000,file=sys.stderr)"],
        tmp_path, 10,
    ))
    assert result["returncode"] == 0
    assert len(result["stdout"]) == len(result["stderr"]) == 256
    assert result["stdout_truncated"] and result["stderr_truncated"]


def test_timeout_preserves_partial_output(tmp_path: Path) -> None:
    result = asyncio.run(execute_command(
        [sys.executable, "-u", "-c", "import time; print('started'); time.sleep(30)"],
        tmp_path, 1,
    ))
    assert result["status"] == "timed_out"
    assert result["timed_out"]
    assert result["returncode"] is not None
    assert result["termination_error"] is None
    assert "started" in result["stdout"]


@pytest.mark.skipif(os.name != "nt", reason="Windows 进程树清理验证")
def test_timeout_terminates_child_process(tmp_path: Path) -> None:
    import ctypes
    from ctypes import wintypes

    script = (
        "import subprocess,sys,time; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
        "print(child.pid,flush=True); time.sleep(30)"
    )
    result = asyncio.run(execute_command([sys.executable, "-u", "-c", script], tmp_path, 2))
    assert result["timed_out"] and result["termination_error"] is None
    child_pid = int(result["stdout"].strip())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, child_pid)
    if handle:
        try:
            exit_code = wintypes.DWORD()
            assert kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            assert exit_code.value != 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    else:
        assert ctypes.get_last_error() == 87  # PID 已不存在


def test_cancel_cleans_up_and_propagates(tmp_path: Path, monkeypatch) -> None:
    created = []
    spawn = asyncio.create_subprocess_exec

    async def track(*args, **kwargs):
        process = await spawn(*args, **kwargs)
        if args[0] == sys.executable:
            created.append(process)
        return process

    monkeypatch.setattr(command_tools.asyncio, "create_subprocess_exec", track)

    async def exercise():
        task = asyncio.create_task(execute_command(
            [sys.executable, "-c", "import time; time.sleep(30)"], tmp_path, 60,
        ))
        try:
            async with asyncio.timeout(5):
                while not created:
                    await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert created[0].returncode is not None
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(exercise())


def test_plugin_registers_command_tool() -> None:
    registered = []
    registry = SimpleNamespace(register_all=registered.extend)
    GetGpuPlugin().register(PluginRegistry(registry))
    assert sum(tool.name == "run_command" for tool in registered) == 1
