from __future__ import annotations

import logging
import asyncio
import json
import time
from dataclasses import replace
from typing import Any
from collections.abc import Awaitable, Callable
from app.agent.services.tool_activity import ToolActivityService, preview, utcnow
from uuid import uuid4

from app.agent.context import RunContext
from app.agent.tools.base import Tool, ToolResult
from app.agent.tools.context import ToolContext
from app.agent.services.approval import ApprovalService
from app.agent.domain.approval import ApprovalStopped

logger = logging.getLogger(__name__)

_ALLOWED_PERMISSIONS = frozenset({"read_only", "control"})


class ToolRegistry:
    """注册与执行入口；control 工具通过注入的审批服务等待用户决定。"""

    def __init__(
        self,
        ctx: ToolContext,
        approval_service: ApprovalService | None = None,
    ) -> None:
        self._ctx = ctx
        self._tools: dict[str, Tool] = {}
        self._owners: dict[str, str] = {}
        self._whitelist: set[str] | None = None
        self._approval_service = approval_service
        self._activity: ToolActivityService | None = None

    def set_activity_service(self, service: ToolActivityService) -> None:
        self._activity = service

    def set_approval_service(self, service: ApprovalService) -> None:
        """仅在应用组装阶段注入，与运行时共享同一 MessageBus。"""
        self._approval_service = service


    def register(self, tool: Tool) -> None:
        if tool.permission not in _ALLOWED_PERMISSIONS:
            raise ValueError(f"工具 {tool.name} 使用了未知权限: {tool.permission}")
        if tool.name in self._tools:
            raise ValueError(f"工具名称重复: {tool.name}")
        self._tools[tool.name] = tool

    def register_all(self, tools: list[Tool]) -> None:
        for tool in tools:
            self.register(tool)

    def replace_owned_tools(self, owner: str, tools: list[Tool]) -> None:
        """原子替换指定来源的动态工具；不能覆盖其他来源或内置工具。"""
        incoming = {tool.name: tool for tool in tools}
        if len(incoming) != len(tools):
            raise ValueError("动态工具名称重复")
        for name, tool in incoming.items():
            if tool.permission not in _ALLOWED_PERMISSIONS:
                raise ValueError(f"工具 {name} 使用了未知权限")
            if name in self._tools and self._owners.get(name) != owner:
                raise ValueError(f"工具名称已被其他来源使用：{name}")
        for name in [name for name, source in self._owners.items() if source == owner]:
            del self._tools[name]
            del self._owners[name]
        self._tools.update(incoming)
        self._owners.update({name: owner for name in incoming})

    def filter_by_names(self, names: list[str]) -> None:
        self._whitelist = set(names)

    def get_tool_schemas(
        self,
        tool_selection:list[str] | None = None,
        permissions: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """返回符合权限和白名单约束的原始工具 schema。"""
        tools = self._tools.values()
        if self._whitelist is not None:
            tools = [tool for tool in tools if tool.name in self._whitelist]
        if permissions is not None:
            tools = [tool for tool in tools if tool.permission in permissions]
        if tool_selection is not None:
            tools = [tool for tool in tools if tool.name in tool_selection]
        return [tool.to_schema() for tool in tools]

    @property
    def tool_schemas(self) -> list[dict[str, Any]]:
        """返回原始工具 schema 列表，不含任何提供商协议包装。"""
        return self.get_tool_schemas()

    async def execute(self, name: str, arguments: dict[str, Any], run_context: RunContext,
                      conversation_id: str, *, tool_call_id: str | None = None,
                      allowed_tools: set[str] | None = None) -> ToolResult:
        origin = run_context.origin
        started = time.perf_counter()
        record = {
            "id": uuid4().hex, "tool_call_id": tool_call_id, "tool_name": name,
            "run_id": origin.run_id if origin else run_context.run_id,
            "channel": origin.channel if origin else "", "conversation_id": conversation_id,
            "execution_id": run_context.run_id,
            "node_id": run_context.repair.node_id if run_context.repair else None,
            "arguments": preview(arguments), "result": None, "error": None,
            "created_at": utcnow(), "revision": 0,
        }

        async def report(status: str, **updates: Any) -> None:
            record.update(updates, status=status, updated_at=utcnow(),
                          duration_ms=int((time.perf_counter() - started) * 1000),
                          revision=record["revision"] + 1)
            if self._activity is not None and origin is not None and origin.conversation_id == conversation_id:
                await self._activity.publish(record)

        try:
            await report("received")
            result = await self._execute(name, arguments, run_context, conversation_id,
                                         tool_call_id=tool_call_id, allowed_tools=allowed_tools, report=report)
            await report("succeeded" if result.output.get("success") else "failed",
                         result=preview(result.output.get("data")),
                         error=preview(result.output["error"]) if "error" in result.output else None)
            return result
        except ApprovalStopped as exc:
            await report(exc.approval.status, error=str(exc))
            raise
        except asyncio.CancelledError:
            await report("cancelled", error="调用已取消；已发生的操作不代表已经回滚。")
            raise
        except Exception as exc:
            await report("failed", error=str(exc))
            raise

    async def _execute(self, name: str, arguments: dict[str, Any], run_context:RunContext, conversation_id: str,
                      *, tool_call_id: str | None = None, allowed_tools: set[str] | None = None,
                       report: Callable[..., Awaitable[None]]) -> ToolResult:
        """普通执行错误包装为 ToolResult；取消和审批停止向上层传播。"""
        started = time.perf_counter()
        tool = self._tools.get(name)

        if tool is None:
            duration_ms = int((time.perf_counter() - started) * 1000)
            return ToolResult(
                output={"success": False, "error": f"未知工具：{name}"},
                duration_ms=duration_ms,
            )

        approval = None
        requested = None
        try:
            if ((allowed_tools is not None and name not in allowed_tools)
                    or (self._whitelist is not None and name not in self._whitelist)):
                raise PermissionError(f"本轮不允许调用工具：{name}")
            # JSON 往返创建独立快照，等待审批期间原始 arguments 的修改不影响执行。
            clean_arguments = json.loads(json.dumps(arguments, ensure_ascii=False, allow_nan=False))
            errors = tool.validate_params(params=clean_arguments)
            if errors:
                return ToolResult(
                    output={"success": False, "error": "; ".join(errors)},
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            if tool.permission == "control":
                origin = run_context.origin
                if origin is None or origin.conversation_id != conversation_id:
                    raise PermissionError("控制工具缺少有效的消息来源，无法请求审批")
                if self._approval_service is None:
                    raise RuntimeError("控制工具未配置审批服务")
                await report("waiting_approval")
                requested = await self._approval_service.request(
                    origin=origin,
                    tool_call_id=f"{run_context.run_id}:{tool_call_id or uuid4().hex}",
                    tool_name=tool.name,
                    arguments=clean_arguments,
                    summary=tool.approval_summary(clean_arguments),
                )
                if requested.status != "approved":
                    raise ApprovalStopped(requested)
                approval = await self._approval_service.claim(requested.id)
                clean_arguments = approval.arguments
            # 开发阶段用得到
            elif tool.permission != "read_only":
                raise ValueError(f"工具 {tool.name} 使用了未知权限: {tool.permission}")
            if tool.inject_conversation_id:
                clean_arguments["conversation_id"] = conversation_id
            await report("running")
            data = await tool.execute(replace(self._ctx), run_context, **clean_arguments)
            execution_error = tool.execution_error(data)
            if approval is not None:
                await self._approval_service.finish(approval.id, "failed" if execution_error else "succeeded")
            duration_ms = int((time.perf_counter() - started) * 1000)
            return ToolResult(
                output={"success": execution_error is None, "data": data,
                        **({"error": execution_error} if execution_error else {})},
                duration_ms=duration_ms,
            )
        except asyncio.CancelledError as e:
            if requested is not None:
                await self._approval_service.abandon(requested.id)
            raise e
        except ApprovalStopped:
            if approval is not None:
                await self._approval_service.finish(approval.id, "failed")
            raise  # 用户决定直接结束本次运行，不能交给模型再次重试或修复。
        except Exception as exc:
            if approval is not None:
                await self._approval_service.finish(approval.id, "failed")
            duration_ms = int((time.perf_counter() - started) * 1000)
            logger.exception("工具 %s 执行失败", tool.name)
            return ToolResult(
                output={"success": False, "error": str(exc)},
                duration_ms=duration_ms,
            )

    def update_context(self, repair_orchestrator_factory) -> None:
        self._ctx = replace(
            self._ctx,
            repair_orchestrator_factory=repair_orchestrator_factory,
        )
