"""控制工具审批链路：使用临时数据库和假工具，不调用模型或真实命令。"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from contextlib import asynccontextmanager
from functools import wraps
from fastapi import FastAPI

from app.agent.bus.events import ApprovalEvent, InboundMessage, OutboundMessage
from app.agent.bus.queue import MessageBus
from app.agent.context import RunContext
from app.agent.domain.approval import ApprovalConflict, ApprovalStopped
from app.agent.domain.execution import ExecutionOrigin, bind_origin
from app.agent.services.approval import ApprovalService
from app.agent.store.sqlstore.approval_store import ApprovalStore
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext
from app.agent.tools.tool_registry import ToolRegistry
from app.agent.looping.core import AgentConsumeLoop
from app.backend.web.control.routes import approvals, conversations
from app.backend.web.service.conversations import WebChatService
from app.backend.web.service.service_container import BackendServices


class RecordingTool(Tool):
    name = "recording_tool"
    description = "记录一次操作"
    permission = "control"
    parameters = {
        "type": "object", "properties": {"value": {"type": "string"}},
        "required": ["value"], "additionalProperties": False,
    }

    def __init__(self):
        self.calls = []

    async def execute(self, ctx, run_context, **kwargs):
        self.calls.append(kwargs)
        return {"value": kwargs["value"]}


@pytest.fixture
def system(tmp_path):
    return lambda: build_system(tmp_path)


def async_test(test):
    @wraps(test)
    def run(system, *args, **kwargs):
        async def scenario():
            async with system() as runtime:
                await test(runtime, *args, **kwargs)
        asyncio.run(scenario())
    return run


@asynccontextmanager
async def build_system(tmp_path):
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    await store.init_db()
    bus = MessageBus()
    service = ApprovalService(store, bus, timeout_seconds=2)
    ctx = ToolContext("", None, None, None)
    registry = ToolRegistry(ctx, service)
    tool = RecordingTool()
    registry.register(tool)
    origin = ExecutionOrigin("web", "conversation-a", "run-a")
    try:
        yield SimpleNamespace(store=store, bus=bus, service=service, registry=registry, tool=tool, origin=origin)
    finally:
        await service.close()
        await store.close()


async def next_event(system):
    return await asyncio.wait_for(system.bus.consume_outbound(), 2)


def invoke(system, arguments=None, *, origin=None, tool_call_id="call-a", context=None):
    return asyncio.create_task(system.registry.execute(
        "recording_tool", arguments or {"value": "original"},
        context or RunContext(origin=origin or system.origin), "conversation-a", tool_call_id=tool_call_id,
    ))


async def decide(system, event, decision="approved", **kwargs):
    return await system.service.decide(event.approval["id"], decision, channel="web",
                                      conversation_id="conversation-a", run_id="run-a", **kwargs)


@async_test
async def test_approve_waits_and_executes_immutable_snapshot_once(system):
    arguments = {"value": "original"}
    task = invoke(system, arguments)
    event = await next_event(system)
    assert event.event_type == "approval_requested"
    assert not task.done() and system.tool.calls == []
    persisted = await system.store.get(event.approval["id"])
    assert persisted.arguments == arguments
    arguments["value"] = "changed"
    detached = persisted.arguments
    detached["value"] = "also changed"
    await decide(system, event)
    await decide(system, event)  # 重复点击不重复执行。
    result = await task
    assert result.output["success"]
    assert system.tool.calls == [{"value": "original", "conversation_id": "conversation-a"}]
    final = await system.store.get(event.approval["id"])
    assert final.execution_status == "succeeded"
    with pytest.raises(ApprovalConflict):
        await system.service.claim(final.id)


@async_test
@pytest.mark.parametrize("outcome", ["rejected", "expired", "cancelled"])
async def test_no_execution_without_approval(system, outcome):
    if outcome == "expired":
        system.service.timeout_seconds = 0.03
    task = invoke(system)
    event = await next_event(system)
    if outcome == "rejected":
        await decide(system, event, "rejected")
    elif outcome == "cancelled":
        task.cancel()
    with pytest.raises(asyncio.CancelledError if outcome == "cancelled" else ApprovalStopped):
        await task
    record = await system.store.get(event.approval["id"])
    assert record.status == outcome
    assert system.tool.calls == []
    with pytest.raises(ApprovalConflict):
        await decide(system, event)


@async_test
async def test_route_cannot_be_spoofed_and_pending_is_source_filtered(system):
    task = invoke(system)
    event = await next_event(system)
    for route in [dict(channel="tui"), dict(channel="web", run_id="wrong"),
                  dict(channel="web", conversation_id="wrong")]:
        with pytest.raises(KeyError):
            await system.service.decide(event.approval["id"], "approved", **route)
    assert await system.service.list_pending(channel="tui") == []
    assert len(await system.service.list_pending(channel="web")) == 1
    assert system.tool.calls == []
    await decide(system, event)
    await task


@async_test
async def test_invalid_parameters_and_missing_origin_fail_before_request(system):
    for arguments in [{"value": "ok", "approved": True}, {"value": 7}]:
        result = await system.registry.execute("recording_tool", arguments,
                                              RunContext(origin=system.origin), "conversation-a")
        assert not result.output["success"]
    result = await system.registry.execute("recording_tool", {"value": "ok"}, RunContext(), "conversation-a")
    assert not result.output["success"]
    assert system.bus.outbound_size == 0 and system.tool.calls == []


@async_test
async def test_read_only_and_unadvertised_tool(system):
    system.tool.permission = "read_only"
    result = await system.registry.execute("recording_tool", {"value": "ok"}, RunContext(), "conversation-a")
    assert result.output["success"] and system.bus.outbound_size == 0
    result = await system.registry.execute("recording_tool", {"value": "no"}, RunContext(), "conversation-a",
                                          allowed_tools=set())
    assert not result.output["success"] and len(system.tool.calls) == 1


@async_test
async def test_service_close_wakes_pending_and_does_not_execute(system):
    task = invoke(system)
    event = await next_event(system)
    await system.service.close()
    with pytest.raises(ApprovalStopped):
        await task
    assert (await system.store.get(event.approval["id"])).status == "cancelled"
    assert system.tool.calls == []


@async_test
async def test_atomic_claim_and_conflicting_clicks(system):
    task = invoke(system)
    event = await next_event(system)
    results = await asyncio.gather(decide(system, event), decide(system, event, "rejected"), return_exceptions=True)
    assert isinstance(results[1], ApprovalConflict)
    await task
    assert len(system.tool.calls) == 1


@async_test
async def test_new_service_never_replays_previous_process_approval(system):
    task = invoke(system)
    event = await next_event(system)
    restarted = ApprovalService(system.store, MessageBus())
    assert await restarted.list_pending(channel="web") == []
    with pytest.raises(KeyError):
        await restarted.decide(event.approval["id"], "approved", channel="web")
    await restarted.close()
    assert not task.done()  # 一个运行时不能取消另一个运行时的审批。
    await decide(system, event)
    await task


@async_test
async def test_nested_contexts_inherit_origin_without_cross_run_leakage(system):
    async def child(origin):
        with bind_origin(origin):
            await asyncio.sleep(0)
            context = RunContext(True, "node")
            return context.origin
    other = replace(system.origin, channel="tui", run_id="run-b")
    assert await asyncio.gather(child(system.origin), child(other)) == [system.origin, other]
    assert RunContext().origin is None


class History:
    def __init__(self):
        self.saved = []

    async def get_or_create(self, conversation_id, title):
        return SimpleNamespace(id=conversation_id)

    async def add_message(self, conversation_id, role, content, **kwargs):
        self.saved.append((conversation_id, role, content))


@async_test
async def test_web_approval_events_do_not_end_run_or_pollute_history_and_can_replay(system):
    history = History()
    web = WebChatService(system.bus, history)
    run_id = await web.send_message("test", "conversation-a")
    event = ApprovalEvent("web", "conversation-a", run_id, "approval_requested", {"id": "id-a"})
    await web._on_agent_message(event)
    await web._on_agent_message(event)
    assert len(history.saved) == 1  # 只有用户消息。
    assert await web.receive_message(run_id, "conversation-a") is event
    assert await web.receive_message(run_id, "conversation-a") is event  # 断线重放。
    with pytest.raises(KeyError):
        await web.receive_message(run_id, "conversation-b")
    final = OutboundMessage("web", "conversation-a", "done", run_id)
    await web._on_agent_message(final)
    assert await web.receive_message(run_id, "conversation-a", after_event_id=event.event_id) is final
    assert web.has_run(run_id, "conversation-a") and len(history.saved) == 2


@async_test
async def test_http_decision_and_sse_continues_after_approval(system):
    history = History()
    web = WebChatService(system.bus, history)
    run_id = await web.send_message("test", "conversation-a")
    system.origin = replace(system.origin, run_id=run_id)
    app = FastAPI()
    app.state.services = BackendServices(web, system.service)
    app.include_router(approvals.router)
    app.include_router(conversations.router)
    task = invoke(system)
    event = await next_event(system)
    await web._on_agent_message(event)
    url = f"/conversations/v1/conversations/conversation-a/runs/{run_id}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        pending = await client.get("/conversations/v1/conversations/conversation-a/approvals")
        assert pending.json()[0]["id"] == event.approval["id"]
        decision_url = url + f"/approvals/{event.approval['id']}/decision"
        assert (await client.post(decision_url, json={"decision": "approved", "arguments": {}})).status_code == 422
        assert (await client.post(decision_url, json={"decision": "approved"})).status_code == 200
        assert (await client.post(decision_url, json={"decision": "approved"})).status_code == 200
        assert (await client.post(decision_url, json={"decision": "rejected"})).status_code == 409
        await task
        resolved = await next_event(system)
        await web._on_agent_message(resolved)
        final = OutboundMessage("web", "conversation-a", "done", run_id)
        await web._on_agent_message(final)
        stream = await client.get(url + "/events")
        assert stream.text.index("approval_requested") < stream.text.index("approval_resolved") < stream.text.index("run_completed")
        replay = await client.get(url + "/events", headers={"Last-Event-ID": event.event_id})
        assert "approval_requested" not in replay.text and "run_completed" in replay.text


@async_test
async def test_approval_wait_does_not_block_other_conversation(system):
    processed_b = asyncio.Event()
    started_a2 = asyncio.Event()
    deps = SimpleNamespace(bus=system.bus, executor=None, cache_bus=None, memory_decision=None)
    loop = AgentConsumeLoop(SimpleNamespace(llm=None), deps, None, None, None, max_concurrent_runs=3)

    async def process(msg):
        if msg.content == "first":
            await system.registry.execute("recording_tool", {"value": "a"}, RunContext(), msg.conversation_id)
        elif msg.conversation_id == "conversation-a":
            started_a2.set()
        else:
            processed_b.set()
        return OutboundMessage(msg.channel, msg.conversation_id, "done", msg.run_id)

    async def no_memory(*args):
        pass

    loop.process = process
    loop._handle_memory_decision = no_memory
    worker = asyncio.create_task(loop.run_forever())
    try:
        await system.bus.publish_inbound(InboundMessage("web", "user", "conversation-a", "first", "run-a"))
        event = await next_event(system)
        await system.bus.publish_inbound(InboundMessage("web", "user", "conversation-a", "second", "run-a2"))
        await system.bus.publish_inbound(InboundMessage("web", "user", "conversation-b", "other", "run-b"))
        await asyncio.wait_for(processed_b.wait(), 1)
        assert not started_a2.is_set()
        await decide(system, event)
        await asyncio.wait_for(started_a2.wait(), 1)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
    assert not loop._active and not system.bus._busy_conversations


@async_test
async def test_bus_routes_approval_to_only_origin_channel(system):
    got_web, got_tui = [], []
    delivered = asyncio.Event()
    async def web(event):
        got_web.append(event)
        delivered.set()
    async def tui(event):
        got_tui.append(event)
    system.bus.subscribe_outbound("web", web)
    system.bus.subscribe_outbound("tui", tui)
    dispatcher = asyncio.create_task(system.bus.dispatch_outbound())
    event = ApprovalEvent("web", "c", "r", "approval_requested", {"id": "a"})
    try:
        await system.bus.publish_outbound(event)
        await asyncio.wait_for(delivered.wait(), 1)
        assert got_web == [event] and got_tui == []
    finally:
        dispatcher.cancel()
        await asyncio.gather(dispatcher, return_exceptions=True)


@async_test
@pytest.mark.parametrize("approve", [True, False])
async def test_tui_buttons_reach_service(system, approve):
    from textual.app import App, ComposeResult
    from app.backend.tui.approval_screen import ApprovalPage

    class ApprovalTestApp(App):
        def compose(self) -> ComposeResult:
            yield ApprovalPage(
                load_pending=lambda: system.service.list_pending(channel="tui"),
                approve=lambda aid: system.service.approve(aid, approved_by="test"),
                reject=lambda aid: system.service.reject(aid, approved_by="test"),
            )

    task = invoke(system, origin=replace(system.origin, channel="tui"))
    await next_event(system)
    async with ApprovalTestApp().run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.click(".approve-approval" if approve else ".reject-approval")
        if approve:
            await pilot.pause()
            await pilot.click("#confirm-approval")
        await pilot.pause()
        if approve:
            assert (await task).output["success"]
        else:
            with pytest.raises(ApprovalStopped):
                await task
    assert len(system.tool.calls) == (1 if approve else 0)


@async_test
async def test_tool_failure_and_execution_cancellation_are_recorded(system):
    async def fail(*args, **kwargs):
        raise RuntimeError("execution failed")
    system.tool.execute = fail
    task = invoke(system)
    event = await next_event(system)
    await decide(system, event)
    assert not (await task).output["success"]
    assert (await system.store.get(event.approval["id"])).execution_status == "failed"
    await next_event(system)  # resolved

    started = asyncio.Event()
    async def wait(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()
    system.tool.execute = wait
    task = invoke(system, tool_call_id="call-b")
    event = await next_event(system)
    await decide(system, event)
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await system.store.get(event.approval["id"])).execution_status == "unknown"


@async_test
async def test_runtime_shutdown_cleans_pending_waiters_and_children(system):
    from app.agent.bootstrap.app import AppRuntime
    class IdleWorker:
        async def run_forever(self):
            await asyncio.Event().wait()
        def stop(self):
            pass
    deps = SimpleNamespace(bus=system.bus, executor=None, cache_bus=None, memory_decision=None)
    worker = AgentConsumeLoop(SimpleNamespace(llm=None), deps, None, None, None)
    async def process(msg):
        await system.registry.execute("recording_tool", {"value": "x"}, RunContext(), msg.conversation_id)
    worker.process = process
    runtime = AppRuntime(None, system.bus, IdleWorker(), worker, IdleWorker(), system.service)
    got = asyncio.Event()
    records = []
    async def capture(event):
        if isinstance(event, ApprovalEvent):
            records.append(event.approval)
            got.set()
    system.bus.subscribe_outbound("web", capture)
    await runtime.start()
    await system.bus.publish_inbound(InboundMessage("web", "user", "conversation-a", "hello", "run-a"))
    await asyncio.wait_for(got.wait(), 1)
    await runtime.close()
    await runtime.close()
    assert not worker._active and not system.service._waiting
    assert (await system.store.get(records[0]["id"])).status == "cancelled"
    assert system.tool.calls == []


def test_builtin_mutating_tools_require_approval():
    from app.agent.plugin.builtin import create_builtin_plugin
    from app.agent.plugin.base import PluginRegistry
    registry = ToolRegistry(ToolContext("", None, None, None))
    create_builtin_plugin().register(PluginRegistry(tools=registry))
    control = {item["name"] for item in registry.get_tool_schemas(permissions={"control"})}
    assert {"write_file", "Upload_file", "create_workspace", "delete_current_workspace", "create_experiment",
            "start_training_in_conda", "repair_manager_tool", "CreateSandbox", "DeleteSandbox", "run_sandbox_command"} <= control
    assert "SandboxStatus" not in control
