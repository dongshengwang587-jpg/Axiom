"""沙箱工具及其共享会话状态，不在导入时连接 Docker。

组装层创建一个 SandboxToolManager，将 get_sandbox_tools(manager) 返回的
工具交给注册表，并在应用退出时 await manager.aclose()。factory 必须每次返回
新的 Sandbox 实例；镜像、挂载位置、网络和资源配置仅由组装层提供。

control 工具需要审批执行端调用 execute；仅注册工具不会接通现有审批流程。
本模块不替代沙箱后端的操作系统隔离、输出限额或进程终止实现。
"""

from __future__ import annotations

import asyncio
import logging
import shlex
from collections.abc import Callable, Coroutine
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator

from app.agent.context import RunContext
from app.agent.sandbox.base import Sandbox, SandboxConfig
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext
from app.agent.tools.file_tools import _workspace_root

logger = logging.getLogger(__name__)
_MAX_OUTPUT_BYTES = 64 * 1024
_EMPTY_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "required": [],
    "additionalProperties": False,
}


@dataclass
class _Session:
    sandbox: Sandbox
    workspace: Path
    unusable: bool = False


class SandboxToolManager:
    """单进程、单事件循环内按会话管理沙箱；同一会话的操作串行执行。"""

    def __init__(
        self,
        factory: Callable[[], Sandbox],
        config: SandboxConfig | None = None,
    ) -> None:
        self._factory = factory
        self._config = deepcopy(config or SandboxConfig())
        workspace = PurePosixPath(self._config.workspace_path)
        if not workspace.is_absolute() or workspace == PurePosixPath("/"):
            raise ValueError("沙箱挂载位置必须是非根目录的 POSIX 绝对路径")
        if ".." in workspace.parts or "\x00" in str(workspace):
            raise ValueError("沙箱挂载位置不能包含 .. 或空字符")
        if type(self._config.timeout_seconds) is not int or self._config.timeout_seconds < 1:
            raise ValueError("沙箱超时上限必须为正整数")
        self._sessions: dict[str, _Session] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._closed = False

    def _lock(self, conversation_id: str) -> asyncio.Lock:
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("缺少当前会话 ID")
        # 不在删除沙箱时移除锁，避免等待旧锁的请求与新锁上的请求并行。
        return self._locks.setdefault(conversation_id, asyncio.Lock())

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("沙箱工具管理器已经关闭")

    async def create(self, ctx: ToolContext, conversation_id: str) -> dict[str, Any]:
        async with self._lock(conversation_id):
            self._ensure_open()
            root = await _workspace_root(ctx, conversation_id)
            session = self._sessions.get(conversation_id)
            if session is not None:
                if session.workspace != root or session.unusable:
                    raise RuntimeError("原沙箱的工作区已变化或状态异常，请先关闭原沙箱")
                if await session.sandbox.is_alive():
                    return self._created_result(reused=True)
                await self._stop(conversation_id)

            startup = asyncio.create_task(self._start(conversation_id, root))
            try:
                # Docker.start 内含线程调用；取消等待并不能阻止容器继续创建。
                await asyncio.shield(startup)
            except asyncio.CancelledError:
                # 等启动真正结束再清理，避免刚清理完又出现一个迟到的容器。
                await _finish_cleanup(self._finish_cancelled_start(startup, conversation_id))
                raise
            except Exception as exc:
                cleanup_error = await self._cleanup(conversation_id)
                if cleanup_error:
                    exc.add_note(f"沙箱清理失败：{cleanup_error}")
                raise
            return self._created_result(reused=False)

    async def _start(self, conversation_id: str, root: Path) -> None:
        # 工厂可能连接 Docker；在线程中运行，避免阻塞 Agent 的事件循环。
        sandbox = await asyncio.to_thread(self._factory)
        if not isinstance(sandbox, Sandbox):
            raise TypeError("沙箱工厂必须返回 Sandbox 实例")
        if any(item.sandbox is sandbox for item in self._sessions.values()):
            raise RuntimeError("沙箱工厂重复返回了其他会话正在使用的实例")
        self._sessions[conversation_id] = _Session(sandbox=sandbox, workspace=root)
        await sandbox.start(str(root), deepcopy(self._config))
        if not await sandbox.is_alive():
            raise RuntimeError("沙箱启动后未处于可用状态")

    async def _finish_cancelled_start(
        self, startup: asyncio.Task[None], conversation_id: str
    ) -> None:
        try:
            await startup
        except Exception:
            logger.exception("取消请求到达后，沙箱启动失败，会话：%s", conversation_id)
        finally:
            await self._cleanup(conversation_id)

    def _created_result(self, *, reused: bool) -> dict[str, Any]:
        return {
            "status": "running",
            "reused": reused,
            "workspace": self._config.workspace_path,
            "workspace_writable": True,
            "network_enabled": self._config.network_enabled,
            "timeout_limit_seconds": min(self._config.timeout_seconds, 600),
            "message": "当前会话工作区已挂载；在挂载目录内写入会修改宿主机工作区文件。",
        }

    async def status(self, conversation_id: str) -> dict[str, Any]:
        async with self._lock(conversation_id):
            self._ensure_open()
            session = self._sessions.get(conversation_id)
            if session is None:
                return {"status": "not_created", "alive": False}
            alive = await session.sandbox.is_alive()
            return {
                "status": "cleanup_required" if session.unusable else (
                    "running" if alive else "stopped"
                ),
                "alive": alive,
                "workspace": self._config.workspace_path,
            }

    async def delete(self, conversation_id: str) -> dict[str, Any]:
        async with self._lock(conversation_id):
            self._ensure_open()
            existed = conversation_id in self._sessions
            await self._stop(conversation_id)
            return {
                "status": "stopped" if existed else "not_created",
                "deleted": existed,
                "message": "沙箱已关闭。工作区文件保留，已经产生的修改不会回滚。"
                if existed else "当前会话没有沙箱，无需关闭。",
            }

    async def run(
        self,
        ctx: ToolContext,
        conversation_id: str,
        command: list[str],
        timeout_seconds: int = 30,
    ) -> dict[str, Any]:
        if not isinstance(command, list) or not command:
            raise ValueError("command 必须是非空参数数组")
        if any(not isinstance(arg, str) or "\x00" in arg for arg in command):
            raise ValueError("command 的每一项必须是不含空字符的字符串")
        if not command[0].strip():
            raise ValueError("command 的第一项必须为程序名称")
        limit = min(self._config.timeout_seconds, 600)
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= limit:
            raise ValueError(f"timeout_seconds 必须是 1 到 {limit} 之间的整数")

        async with self._lock(conversation_id):
            self._ensure_open()
            root = await _workspace_root(ctx, conversation_id)
            session = self._sessions.get(conversation_id)
            if session is None:
                raise RuntimeError("当前会话尚未创建沙箱，请先调用 CreateSandbox")
            if session.workspace != root or session.unusable:
                raise RuntimeError("沙箱工作区已变化或状态异常，请关闭后重新创建")
            if not await session.sandbox.is_alive():
                raise RuntimeError("沙箱已停止，请重新创建")

            # 现有 Sandbox.exec 接收 POSIX shell 字符串；逐参数转义，不直接拼接。
            try:
                result = await asyncio.wait_for(
                    session.sandbox.exec(
                        shlex.join(command), timeout_seconds=timeout_seconds
                    ),
                    timeout=timeout_seconds + 1,
                )
            except asyncio.CancelledError:
                await _finish_cleanup(self._cleanup(conversation_id))
                raise
            except TimeoutError:
                cleanup_error = await self._cleanup(conversation_id)
                return {
                    "status": "timed_out",
                    "returncode": None,
                    "stdout": "",
                    "stderr": "沙箱命令等待超时，已请求关闭整个沙箱。",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "timed_out": True,
                    "cleanup_error": cleanup_error,
                    "sandbox_reusable": False,
                }
            except Exception as exc:
                cleanup_error = await self._cleanup(conversation_id)
                if cleanup_error:
                    exc.add_note(f"沙箱清理失败：{cleanup_error}")
                raise

            # 现有后端用 124 表示超时，但程序也可能主动返回 124。
            # 不伪造确定的超时结论；保守关闭沙箱，防止复用仍有命令运行的环境。
            cleanup_error = None
            if result.exit_code == 124:
                cleanup_error = await self._cleanup(conversation_id)
            stdout, stdout_truncated = _truncate(result.stdout)
            stderr, stderr_truncated = _truncate(result.stderr)
            return {
                "status": "succeeded" if result.exit_code == 0 else "failed",
                "returncode": result.exit_code,
                "stdout": stdout,
                "stderr": stderr,
                "stdout_truncated": stdout_truncated,
                "stderr_truncated": stderr_truncated,
                "timed_out": None if result.exit_code == 124 else False,
                "cleanup_error": cleanup_error,
                "sandbox_reusable": result.exit_code != 124,
            }

    async def _stop(self, conversation_id: str) -> None:
        session = self._sessions.get(conversation_id)
        if session is None:
            return
        session.unusable = True
        await session.sandbox.stop()
        self._sessions.pop(conversation_id, None)

    async def _cleanup(self, conversation_id: str) -> str | None:
        try:
            await self._stop(conversation_id)
        except Exception as exc:
            logger.exception("沙箱清理失败，会话：%s", conversation_id)
            return str(exc)
        return None

    async def aclose(self) -> None:
        """停止接收新操作，等待正在执行的操作结束，关闭所有会话沙箱。"""
        self._closed = True
        errors: list[Exception] = []
        for conversation_id, lock in list(self._locks.items()):
            async with lock:
                try:
                    await self._stop(conversation_id)
                except Exception as exc:
                    errors.append(exc)
        if errors:
            raise ExceptionGroup("部分沙箱关闭失败，可以再次调用 aclose 重试清理", errors)


async def _finish_cleanup(cleanup: Coroutine[Any, Any, object]) -> None:
    """已捕获取消后完成清理；连续 cancel 不得提前释放会话锁。"""
    task = asyncio.create_task(cleanup)
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # 外层取消分支会重新 raise；这里只延迟传播，直至资源处理结束。
            continue
    task.result()


def _truncate(text: str) -> tuple[str, bool]:
    encoded = text.encode("utf-8")
    if len(encoded) <= _MAX_OUTPUT_BYTES:
        return text, False
    return encoded[:_MAX_OUTPUT_BYTES].decode("utf-8", errors="ignore"), True


class _SandboxTool(Tool):

    @staticmethod
    def _get_manager(ctx: ToolContext) -> SandboxToolManager:
        manager = ctx.sandbox_manager
        if manager is None:
            raise RuntimeError("未配置沙箱管理器")
        return manager

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return [
            f"{error.json_path}: {error.message}"
            for error in Draft202012Validator(self.parameters).iter_errors(params)
        ]

    def _conversation_id(self, kwargs: dict[str, Any]) -> str:
        conversation_id = kwargs.get("conversation_id")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("conversation_id 必须由执行上下文提供")
        arguments = {key: value for key, value in kwargs.items() if key != "conversation_id"}
        errors = self.validate_params(arguments)
        if errors:
            raise ValueError("; ".join(errors))
        return conversation_id


class CreateSandbox(_SandboxTool):
    permission = "control"
    name = "CreateSandbox"

    description = (
        "为当前会话创建隔离执行环境，将已有工作区以可写方式挂载到配置的容器目录。"
        "需要先创建会话工作区；已有可用沙箱时复用，不重复创建。"
        "镜像、网络和资源上限由后端配置，不接受模型指定宿主机挂载路径。"
        "创建成功仅表示执行环境可用，不代表脚本已执行。"
        "工作区内的写入会保留到宿主机，本工具不会自动创建测试副本。"
    )
    parameters = deepcopy(_EMPTY_PARAMETERS)

    async def execute(
        self, ctx: ToolContext, run_context: RunContext, **kwargs: Any
    ) -> dict[str, Any]:
        manager = self._get_manager(ctx)
        conversation_id = self._conversation_id(kwargs)
        return await manager.create(ctx, conversation_id)


class DeleteSandbox(_SandboxTool):
    permission = "control"
    name = "DeleteSandbox"

    description = (
        "关闭并释放当前会话的沙箱执行环境。"
        "同一会话正在执行命令时等待该工具调用结束，不用于立即中断命令。"
        "未创建沙箱时返回无需关闭；不删除宿主机工作区，也不回滚文件修改。"
    )
    parameters = deepcopy(_EMPTY_PARAMETERS)

    async def execute(
        self, ctx: ToolContext, run_context: RunContext, **kwargs: Any
    ) -> dict[str, Any]:
        manager = self._get_manager(ctx)
        conversation_id = self._conversation_id(kwargs)
        return await manager.delete(conversation_id)


class SandboxStatus(_SandboxTool):
    name = "SandboxStatus"

    description = (
        "查询当前会话沙箱是否已创建、是否可用或是否需要清理。"
        "不会创建沙箱或执行任务；沙箱运行中不表示任务成功。"
        "与本会话其他沙箱操作串行，不用于实时查询正在执行的命令进度。"
    )
    parameters = deepcopy(_EMPTY_PARAMETERS)

    async def execute(
        self, ctx: ToolContext, run_context: RunContext, **kwargs: Any
    ) -> dict[str, Any]:
        manager = self._get_manager(ctx)
        conversation_id = self._conversation_id(kwargs)
        return await manager.status(conversation_id)


class RunSandboxCommand(_SandboxTool):
    def execution_error(self, data: Any) -> str | None:
        if data.get("status") in {"failed", "timed_out"} or data.get("returncode") not in (None, 0):
            return str(data.get("stderr") or f"命令退出码：{data.get('returncode')}")
        return super().execution_error(data)
    permission = "control"
    name = "run_sandbox_command"

    description = (
        "在当前会话已创建的沙箱内执行命令，等待退出或超时，返回退出码及输出。"
        "使用沙箱内的程序、依赖和 POSIX 路径，例如 /workspace/test.py，"
        "不能直接使用宿主机 Windows Python 或 Conda 环境。"
        "command 为程序和参数数组，不自动解析管道、重定向或 &&。"
        "命令在沙箱挂载目录启动；文件访问边界由沙箱后端控制。"
        "每个输出流最多返回前 64 KiB；退出码 0 不自动证明任务目标实现。"
        "退出码 124 可能表示超时，此时 timed_out 为 null，工具会请求关闭沙箱；"
        "cleanup_error 非空表示清理失败，不得假定命令已终止。"
        "执行失败不会自动在宿主机重试。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "command": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string"},
                "description": "程序及参数，例如 ['python', '/workspace/test.py']。",
            },
            "timeout_seconds": {
                "type": "integer",
                "minimum": 1,
                "maximum": 600,
                "default": 30,
                "description": "等待秒数，默认 30；还须不超过创建沙箱时返回的上限。",
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    }

    async def execute(
        self, ctx: ToolContext, run_context: RunContext, **kwargs: Any
    ) -> dict[str, Any]:
        manager = self._get_manager(ctx)
        conversation_id = self._conversation_id(kwargs)
        return await manager.run(
            ctx, conversation_id, kwargs["command"], kwargs.get("timeout_seconds", 30)
        )


def get_sandbox_tools() -> list[Tool]:
    """返回共享管理器的工具；manager 的创建与关闭由应用组装层负责。"""
    return [
        CreateSandbox(),
        DeleteSandbox(),
        SandboxStatus(),
        RunSandboxCommand(),
    ]
