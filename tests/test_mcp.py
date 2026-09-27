"""MCP 管理、审批回归及真实本地 stdio / HTTP 握手测试。"""
from __future__ import annotations

import asyncio
import copy
import runpy
import socket
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mcp.types import CallToolResult, TextContent, Tool as RemoteTool
from pydantic import ValidationError

from app.agent.bus.queue import MessageBus
from app.agent.context import RunContext
from app.agent.domain.approval import ApprovalStopped
from app.agent.domain.execution import ExecutionOrigin
from app.agent.mcp import MCPClientManager, MCPConfig, MCPServerConfig, load_mcp_config
from app.agent.mcp.connection_manager import MCPConnection
from app.agent.mcp.errors import MCPClientError, MCPRequestTimeout, MCPToolUnavailable
from app.agent.mcp.tool_discovery import exposed_name
from app.agent.services.approval import ApprovalService
from app.agent.services.tool_activity import ToolActivityService
from app.agent.store.sqlstore.approval_store import ApprovalStore
from app.agent.store.sqlstore.tool_call_store import ToolCallStore
from app.agent.tools.context import ToolContext
from app.agent.tools.tool_registry import ToolRegistry
from app.agent.tools.tool_section import ToolSection

SCHEMA = {
    "type": "object", "properties": {"text": {"type": "string"}},
    "required": ["text"], "additionalProperties": False,
}
FIXTURE = Path(__file__).with_name("mcp_fixture_server.py")


def configuration(**overrides):
    return MCPServerConfig.model_validate({
        "id": "demo", "transport": "stdio", "command": sys.executable,
        "tool_permissions": {"echo": "read_only"}, **overrides,
    })


class FakeClient:
    def __init__(self):
        self.session = self
        self.tools = [RemoteTool(name="echo", description="echo", input_schema=copy.deepcopy(SCHEMA))]
        self.calls = []
        self.delay = 0
        self.fail = False

    async def list_tools(self, **kwargs):
        return SimpleNamespace(tools=self.tools, next_cursor=None)

    async def call_tool(self, name, arguments):
        self.calls.append((name, copy.deepcopy(arguments)))
        await asyncio.sleep(self.delay)
        return CallToolResult(
            content=[TextContent(type="text", text="failed" if self.fail else "ok")],
            structured_content=arguments, is_error=self.fail,
        )


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()
        self.entered = []
        self.exited = []
        self.managers = []
        self.registry = ToolRegistry(ToolContext("", None, None, None))
        self.context = RunContext(origin=ExecutionOrigin("web", "chat", "run"))

    @asynccontextmanager
    async def factory(self, config):
        self.entered.append(asyncio.current_task())
        try:
            yield self.client
        finally:
            self.exited.append(asyncio.current_task())

    def manager(self, *configs, factory=None):
        manager = MCPClientManager(
            MCPConfig(servers=list(configs) or [configuration()]), self.registry,
            client_factory=factory or self.factory,
        )
        self.managers.append(manager)
        return manager

    async def asyncTearDown(self):
        for manager in self.managers:
            await manager.aclose()

    async def invoke(self, arguments=None, name="echo"):
        return await self.registry.execute(
            exposed_name("demo", name), arguments if arguments is not None else {"text": "hello"},
            self.context, "chat",
        )

    async def test_registry_selection_lifecycle_and_exact_arguments(self):
        manager = self.manager()
        await manager.start()
        await manager.start()
        self.assertEqual(len(self.entered), 1)
        selection = ToolSection(
            self.registry, SimpleNamespace(format_tools=lambda tools: tools), manager.tool_names,
        )
        self.assertEqual(len(selection.tool_select("main_task_tools_names")), 1)
        self.assertEqual(selection.tool_select("repair_task_tools_names"), [])
        result = await self.invoke()
        self.assertTrue(result.output["success"])
        self.assertEqual(self.client.calls, [("echo", {"text": "hello"})])
        await manager.stop()
        self.assertEqual(self.registry.tool_schemas, [])
        self.assertEqual(self.entered, self.exited)
        await manager.start()
        self.assertEqual(len(self.entered), 2)

    async def test_remote_conversation_id_preserved_and_validation_blocks_call(self):
        self.client.tools[0].input_schema["properties"]["conversation_id"] = {"type": "string"}
        await self.manager().start()
        self.assertFalse((await self.invoke({"text": 3})).output["success"])
        self.assertEqual(self.client.calls, [])
        await self.invoke({"text": "hi", "conversation_id": "external-chat"})
        self.assertEqual(self.client.calls[0][1]["conversation_id"], "external-chat")

    async def test_remote_is_error_and_activity(self):
        self.client.fail = True
        store = ToolCallStore(":memory:")
        await store.init_db()
        bus = MessageBus()
        self.registry.set_activity_service(ToolActivityService(store, bus))
        try:
            await self.manager().start()
            result = await self.invoke()
            self.assertFalse(result.output["success"])
            self.assertEqual(result.output["error"], "failed")
            records = await store.list_calls("web", "chat")
            self.assertEqual(records[0]["status"], "failed")
        finally:
            await store.close()

    async def test_refresh_reconnect_and_old_handles(self):
        manager = self.manager()
        await manager.start()
        old = self.registry._tools[exposed_name("demo", "echo")]
        await manager.refresh_tools("demo")
        with self.assertRaises(MCPToolUnavailable):
            await old.execute(None, self.context, text="stale")
        await manager.reconnect("demo")
        self.assertTrue((await self.invoke()).output["success"])
        self.client.tools = []
        await manager.refresh_tools("demo")
        self.assertEqual(self.registry.tool_schemas, [])

    async def test_default_control_approval_and_stale_approval(self):
        store = ApprovalStore(":memory:")
        await store.init_db()
        bus = MessageBus()
        service = ApprovalService(store, bus, timeout_seconds=5)
        self.registry.set_approval_service(service)
        manager = self.manager(configuration(tool_permissions={}))
        await manager.start()
        try:
            for decision, refresh in [("approved", False), ("rejected", False), ("approved", True)]:
                task = asyncio.create_task(self.invoke())
                while True:
                    event = await asyncio.wait_for(bus.consume_outbound(), 2)
                    if event.event_type == "approval_requested":
                        break
                before = len(self.client.calls)
                self.assertFalse(task.done())
                if refresh:
                    await manager.refresh_tools("demo")
                await service.decide(event.approval["id"], decision,
                                     channel="web", conversation_id="chat", run_id="run")
                if decision == "rejected":
                    with self.assertRaises(ApprovalStopped):
                        await task
                else:
                    result = await task
                    self.assertEqual(result.output["success"], not refresh)
                self.assertEqual(len(self.client.calls), before + (decision == "approved" and not refresh))
        finally:
            await service.close()
            await store.close()

    async def test_timeout_and_cancellation_do_not_replay(self):
        self.client.delay = 30
        manager = self.manager(configuration(request_timeout=.03))
        await manager.start()
        connection = manager._connections["demo"]
        with self.assertRaises(MCPRequestTimeout):
            await connection.request(lambda client: client.call_tool("echo", {"text": "x"}))
        self.assertEqual(len(self.client.calls), 1)
        task = asyncio.create_task(self.invoke())
        await asyncio.sleep(.005)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(len(self.client.calls), 2)
        self.assertEqual(connection._calls, set())

    async def test_close_cancels_active_calls(self):
        self.client.delay = 30
        manager = self.manager()
        await manager.start()
        task = asyncio.create_task(self.invoke())
        await asyncio.sleep(.01)
        await manager.aclose()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.entered, self.exited)

    async def test_disconnect_failure_removes_tools_from_selection(self):
        manager = self.manager()
        await manager.start()
        async def broken(name, arguments):
            raise ConnectionResetError("private-credential")
        self.client.call_tool = broken
        with self.assertLogs("app.agent.tools.tool_registry", level="ERROR") as logs:
            result = await self.invoke()
        self.assertNotIn("private-credential", "\n".join(logs.output))
        self.assertFalse(result.output["success"])
        self.assertNotIn("private-credential", result.output["error"])
        self.assertEqual(manager.list_servers()[0].state, "error")
        self.assertEqual(manager.tool_names("main_task_tools_names"), [])

    async def test_name_conflict_does_not_replace_existing_tools(self):
        manager = self.manager()
        await manager.start()
        original = self.registry._tools[exposed_name("demo", "echo")]
        with self.assertRaises(ValueError):
            self.registry.replace_owned_tools("another-source", [original])
        self.assertIs(self.registry._tools[original.name], original)

    async def test_multiple_servers_are_isolated(self):
        manager = self.manager(configuration(), configuration(id="other"))
        await manager.start()
        self.assertEqual(len(self.registry.tool_schemas), 2)
        await manager.disconnect("other")
        self.assertEqual(manager.tool_names("main_task_tools_names"), [exposed_name("demo", "echo")])
        self.assertTrue((await self.invoke()).output["success"])

    async def test_optional_failure_and_required_failure_cleanup(self):
        @asynccontextmanager
        async def factory(config):
            if config.id == "bad":
                raise RuntimeError("secret-token")
            async with self.factory(config) as client:
                yield client
        manager = self.manager(configuration(), configuration(id="bad"), factory=factory)
        statuses = await manager.start()
        self.assertEqual([s.state for s in statuses], ["ready", "error"])
        self.assertNotIn("secret-token", str(statuses))
        await manager.aclose()
        required = self.manager(configuration(), configuration(id="bad", required=True), factory=factory)
        with self.assertRaises(MCPClientError):
            await required.start()
        self.assertEqual(self.registry.tool_schemas, [])
        self.assertEqual(self.entered, self.exited)

    async def test_connect_timeout_and_cancel_cleanup(self):
        @asynccontextmanager
        async def delayed(config):
            self.entered.append(asyncio.current_task())
            try:
                await asyncio.sleep(30)
                yield self.client
            finally:
                self.exited.append(asyncio.current_task())
        connection = MCPConnection(configuration(connect_timeout=.02), delayed)
        with self.assertRaises(MCPClientError):
            await connection.connect()
        self.assertEqual(self.entered, self.exited)
        task = asyncio.create_task(connection.connect())
        await asyncio.sleep(.005)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.entered, self.exited)

    async def test_pagination_allowlist_and_duplicate_cursor(self):
        pages = []
        async def list_tools(*, cursor, **kwargs):
            pages.append(cursor)
            if cursor is None:
                return SimpleNamespace(tools=self.client.tools, next_cursor="two")
            return SimpleNamespace(tools=[RemoteTool(name="other", input_schema=SCHEMA)], next_cursor=None)
        self.client.list_tools = list_tools
        manager = self.manager(configuration(allowed_tools=["other"]))
        await manager.start()
        self.assertEqual(pages, [None, "two"])
        self.assertEqual(manager.tool_names("main_task_tools_names"), [exposed_name("demo", "other")])
        async def loop(**kwargs):
            return SimpleNamespace(tools=[], next_cursor="repeat")
        self.client.list_tools = loop
        with self.assertRaises(MCPClientError):
            await manager.refresh_tools("demo")
        self.assertEqual(self.registry.tool_schemas, [])

    async def test_unsafe_schema_and_name_isolation(self):
        self.assertNotEqual(exposed_name("a", "b/c"), exposed_name("a", "b_c"))
        self.assertLessEqual(len(exposed_name("a" * 32, "工具" * 100)), 64)
        self.client.tools[0].input_schema["properties"]["text"] = {"$ref": "https://example.com/schema"}
        manager = self.manager(configuration(required=True))
        with self.assertRaises(MCPClientError):
            await manager.start()
        self.assertEqual(self.registry.tool_schemas, [])

    async def test_config_validation_and_no_configuration(self):
        self.assertEqual(load_mcp_config(None).servers, [])
        for fields in [{"command": ""}, {"cwd": "relative"}, {"transport": "streamable_http"},
                       {"id": "bad/name"}, {"request_timeout": 0}, {"unexpected": 1}]:
            with self.assertRaises(ValidationError):
                configuration(**fields)
        with self.assertRaises(ValidationError):
            MCPConfig(servers=[configuration(), configuration()])
        empty = MCPClientManager(registry=self.registry)
        await empty.start()
        await empty.aclose()

    async def test_real_stdio_roundtrip_failure_and_reconnect(self):
        manager = MCPClientManager(MCPConfig(servers=[configuration(
            args=["-B", str(FIXTURE)],
            tool_permissions={"echo": "read_only", "fail": "read_only", "slow": "read_only"},
            required=True,
        )]), self.registry)
        self.managers.append(manager)
        await manager.start()
        result = await self.invoke({"text": "你好", "conversation_id": "remote"})
        self.assertTrue(result.output["success"], result.output)
        self.assertEqual(result.output["data"]["structuredContent"], {"text": "你好", "conversation_id": "remote"})
        result = await self.invoke({}, "fail")
        self.assertFalse(result.output["success"])
        await manager.reconnect("demo")
        self.assertTrue((await self.invoke()).output["success"])
        slow = asyncio.create_task(self.invoke({}, "slow"))
        await asyncio.sleep(.05)
        slow.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await slow
        self.assertTrue((await self.invoke()).output["success"])
        slow = asyncio.create_task(self.invoke({}, "slow"))
        await asyncio.sleep(.05)
        await manager.stop()
        with self.assertRaises(asyncio.CancelledError):
            await slow
        self.assertEqual(manager.list_servers()[0].state, "disconnected")

    async def test_real_streamable_http_with_authorization_header(self):
        import uvicorn
        server = runpy.run_path(str(FIXTURE))["server"]
        asgi = server.streamable_http_app(json_response=True)
        seen = []
        class AuthRecorder:
            async def __call__(self, scope, receive, send):
                if scope["type"] == "http":
                    seen.append(dict(scope["headers"]).get(b"authorization"))
                await asgi(scope, receive, send)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        uvserver = uvicorn.Server(uvicorn.Config(AuthRecorder(), log_level="error"))
        worker = asyncio.create_task(uvserver.serve(sockets=[sock]))
        manager = MCPClientManager(MCPConfig(servers=[MCPServerConfig(
            id="demo", transport="streamable_http", url=f"http://127.0.0.1:{port}/mcp",
            required=True, headers_from_env={"Authorization": "TRAINPILOT_MCP_TEST_TOKEN"},
            tool_permissions={"echo": "read_only"},
        )]), self.registry)
        self.managers.append(manager)
        try:
            async with asyncio.timeout(5):
                while not uvserver.started:
                    if worker.done():
                        await worker
                    await asyncio.sleep(.01)
            with patch.dict("os.environ", {"TRAINPILOT_MCP_TEST_TOKEN": "Bearer local-test"}):
                await manager.start()
                self.assertTrue((await self.invoke()).output["success"])
            self.assertTrue(seen)
            self.assertTrue(all(value == b"Bearer local-test" for value in seen))
        finally:
            await manager.aclose()
            uvserver.should_exit = True
            await asyncio.wait_for(worker, 10)
            sock.close()
