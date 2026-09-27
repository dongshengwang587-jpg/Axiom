import asyncio
import unittest

import httpx
from fastapi import FastAPI

from app.agent.bus.events import ApprovalEvent, OutboundMessage, ToolCallEvent
from app.agent.bus.queue import MessageBus
from app.agent.context import RunContext
from app.agent.domain.approval import ApprovalStopped
from app.agent.domain.execution import ExecutionOrigin
from app.agent.services.approval import ApprovalService
from app.agent.services.tool_activity import ToolActivityService, preview
from app.agent.store.sqlstore.approval_store import ApprovalStore
from app.agent.store.sqlstore.tool_call_store import ToolCallStore
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext
from app.agent.tools.sandbox_tools import RunSandboxCommand
from app.agent.tools.tool_registry import ToolRegistry
from app.backend.web.service.conversations import WebChatService
from app.backend.web.service.service_container import BackendServices
from app.backend.web.control.routes.conversations import router


class Demo(Tool):
    name = "demo"
    description = "demo"
    parameters = {"type": "object", "properties": {}, "additionalProperties": False}

    async def execute(self, ctx, run_context, **kwargs):
        return {"status": "failed"}  # 查询到的业务状态，不是工具自身失败。


class History:
    def __init__(self):
        self.saved = []

    async def get_or_create(self, *args):
        pass

    async def add_message(self, *args, **kwargs):
        self.saved.append(args)


class ToolActivityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = ToolCallStore(":memory:")
        self.approvals = ApprovalStore(":memory:")
        await self.store.init_db()
        await self.approvals.init_db()
        self.bus = MessageBus()
        self.service = ToolActivityService(self.store, self.bus)
        self.approval_service = ApprovalService(self.approvals, self.bus, timeout_seconds=.1)
        self.registry = ToolRegistry(ToolContext("", None, None, None), self.approval_service)
        self.registry.set_activity_service(self.service)
        self.tool = Demo()
        self.registry.register(self.tool)
        self.context = RunContext(origin=ExecutionOrigin("web", "c", "r"))

    async def asyncTearDown(self):
        await self.approval_service.close()
        await self.approvals.close()
        await self.store.close()

    async def execute(self, name="demo", arguments=None):
        return await self.registry.execute(name, arguments or {}, self.context, "c")

    async def events(self):
        items = []
        while self.bus.outbound_size:
            event = await self.bus.consume_outbound()
            if isinstance(event, ToolCallEvent):
                items.append(event.tool_call)
        return items

    async def test_success_persistence_unique_calls_and_source_isolation(self):
        self.assertTrue((await self.execute()).output["success"])
        events = await self.events()
        self.assertEqual([e["status"] for e in events], ["received", "running", "succeeded"])
        self.assertEqual(len({e["id"] for e in events}), 1)
        await self.execute()
        records = await self.service.list_calls("web", "c")
        self.assertEqual(len(records), 2)
        self.assertNotEqual(records[0]["id"], records[1]["id"])
        self.assertEqual(await self.service.list_calls("tui", "c"), [])
        self.assertEqual(await self.service.list_calls("web", "other"), [])

    async def test_unknown_tool_and_invalid_arguments(self):
        for name, args in [("missing", {}), ("demo", {"extra": 1})]:
            self.assertFalse((await self.execute(name, args)).output["success"])
            events = await self.events()
            self.assertEqual([e["status"] for e in events], ["received", "failed"])

    async def test_explicit_failure_and_exception(self):
        async def failed(*args, **kwargs):
            return {"success": False, "error": "failed result"}
        self.tool.execute = failed
        self.assertFalse((await self.execute()).output["success"])
        self.assertEqual((await self.events())[-1]["status"], "failed")
        async def raises(*args, **kwargs):
            raise ValueError("broken")
        self.tool.execute = raises
        self.assertFalse((await self.execute()).output["success"])
        self.assertIn("broken", (await self.events())[-1]["error"])

    async def test_sandbox_failure_contract(self):
        tool = RunSandboxCommand()
        self.assertIsNotNone(tool.execution_error({"returncode": 2, "stderr": "bad"}))
        self.assertIsNotNone(tool.execution_error({"status": "timed_out", "returncode": None}))
        self.assertIsNone(tool.execution_error({"returncode": 0}))

    async def test_rejected_and_expired(self):
        self.tool.permission = "control"
        for decision in ["rejected", "expired"]:
            task = asyncio.create_task(self.execute())
            while True:
                event = await asyncio.wait_for(self.bus.consume_outbound(), 1)
                if isinstance(event, ApprovalEvent):
                    break
            if decision == "rejected":
                await self.approval_service.decide(event.approval["id"], "rejected", channel="web")
            with self.assertRaises(ApprovalStopped):
                await task
            self.assertEqual((await self.events())[-1]["status"], decision)

    async def test_cancel_running(self):
        started = asyncio.Event()
        async def waiting(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()
        self.tool.execute = waiting
        task = asyncio.create_task(self.execute())
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual((await self.events())[-1]["status"], "cancelled")

    async def test_web_events_replay_and_history_endpoint(self):
        history = History()
        web = WebChatService(self.bus, history)
        run_id = await web.send_message("hello", "c")
        self.context = RunContext(origin=ExecutionOrigin("web", "c", run_id))
        await self.execute()
        while self.bus.outbound_size:
            await web._on_agent_message(await self.bus.consume_outbound())
        self.assertEqual(len(history.saved), 1)
        final = OutboundMessage("web", "c", "done", run_id)
        await web._on_agent_message(final)
        app = FastAPI()
        app.state.services = BackendServices(web, self.approval_service, self.service)
        app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            response = await client.get("/conversations/v1/conversations/c/tool-calls")
            self.assertEqual(response.json()["tool_calls"][0]["status"], "succeeded")
            stream = await client.get(f"/conversations/v1/conversations/c/runs/{run_id}/events")
            self.assertEqual(stream.text.count("event: tool_call_updated"), 3)
            self.assertIn("event: run_completed", stream.text)

    async def test_restart_and_preview(self):
        await self.execute()
        record = (await self.store.list_calls("web", "c"))[0]
        record["status"] = "running"
        await self.store.save(record)
        replacement = ToolActivityService(self.store, self.bus)
        self.assertEqual((await replacement.list_calls("web", "c"))[0]["status"], "interrupted")
        self.assertNotIn("sensitive-value", preview({"api_key": "sensitive-value"}))
        self.assertLess(len(preview("x" * 20000)), 12100)

    async def test_mutating_tool_failures_are_not_swallowed(self):
        from unittest.mock import patch
        from app.agent.tools.workspace_tools import DeleteCurrentWorkspaceTool
        from app.agent.tools.repair_tools import Repair_ManagerTool
        with patch("app.agent.tools.workspace_tools.delete_path", side_effect=OSError("denied")):
            with self.assertRaises(OSError):
                await DeleteCurrentWorkspaceTool().execute(None, self.context, conversation_id="c", workspace_path="unused")
        self.assertEqual(Repair_ManagerTool().execution_error({"status": {"status": "blocked", "reason": "no evidence"}}), "no evidence")
