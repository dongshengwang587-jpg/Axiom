import asyncio
import json
import logging
from typing import Any
from uuid import uuid4

from app.agent.llm.reponse_format_repair import ResponseFormatRepairError
from app.agent.context import ContextBuilder, MainTaskContextRequest
from app.agent.bus.events import InboundMessage, OutboundMessage
from app.agent.looping.ports import AgentWorkerConfig, AgentWorkerDeps
from app.agent.context.prompts import TASK_EXECUTOR_RESPONSE_FORMAT,TASK_EXECUTOR_RESPONSE_SCHEMA,TASK_EXECUTOR_PROMPT
from app.agent.tools.tool_section import ToolSection
from app.agent.llm.reponse_format_repair import ResponseFormatRepairer
from app.agent.domain.execution import ExecutionOrigin, bind_origin
from app.agent.domain.approval import ApprovalStopped


logger = logging.getLogger(__name__)


class AgentConsumeLoop:
    """主循环：从 MessageBus 消费 InboundMessage，
    驱动 LLM + 工具调用，将结果发回 MessageBus。
    """

    def __init__(self, config: AgentWorkerConfig, agent_deps: AgentWorkerDeps,context:ContextBuilder[MainTaskContextRequest], tool_selection:ToolSection, response_format_repairer:ResponseFormatRepairer,
                 *, max_concurrent_runs: int = 8):
        if max_concurrent_runs < 1:
            raise ValueError("max_concurrent_runs 必须大于 0")
        self._slots = asyncio.Semaphore(max_concurrent_runs)
        self._active: set[asyncio.Task[None]] = set()
        self.llm = config.llm
        self.bus = agent_deps.bus
        self.executor = agent_deps.executor
        self.cache_bus = agent_deps.cache_bus
        self._memory_decision = agent_deps.memory_decision
        self.context = context
        self.tool_section = tool_selection
        self.response_format_repairer = response_format_repairer

        self.running = False


    async def process(self, msg: InboundMessage) -> OutboundMessage:
        data: dict[str, Any] = {}
        # 1.构造会话上下文
        context = await self.context.build_context(TASK_EXECUTOR_PROMPT,request=MainTaskContextRequest(
            question=msg.content,
            conversation_id=msg.conversation_id,
        ))
        # 2.组装工具
        tools = self.tool_section.tool_select("main_task_tools_names")
        # 3.发起会话
        response = await self.executor.execute(context, tools, self.llm.max_iterations,msg.conversation_id,TASK_EXECUTOR_RESPONSE_FORMAT,run_context=None)
        try:
            # 4.校验返回结果
            data = await self.response_format_repairer.repair(TASK_EXECUTOR_RESPONSE_SCHEMA, response)
        except (ResponseFormatRepairError, ValueError) as e:
            return OutboundMessage(
            channel=msg.channel,
            conversation_id=msg.conversation_id,
            content=str(e),
            run_id=msg.run_id,
            status="failed",
        )
        result = data["result"]
        content = (
            result
            if isinstance(result, str)
            else json.dumps(result, ensure_ascii=False, indent=2)
        )

        return OutboundMessage(
            channel=msg.channel,
            conversation_id=msg.conversation_id,
            content=content,
            run_id=msg.run_id,
        )

    async def run_forever(self):
        """同会话串行，不同会话有限并发；等待人工审批不独占消费者。"""
        self.running = True
        try:
            while self.running:
                await self._slots.acquire()
                try:
                    msg = await self.bus.consume_inbound()
                except BaseException:
                    self._slots.release()
                    raise
                if msg.run_id is None:
                    msg.run_id = uuid4().hex
                task = asyncio.create_task(self._handle_message(msg), name=f"agent-run-{msg.run_id}")
                self._active.add(task)
                task.add_done_callback(self._active.discard)
        finally:
            self.running = False
            tasks = list(self._active)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _handle_message(self, msg: InboundMessage) -> None:
        outbound_published = False
        try:
            origin = ExecutionOrigin(msg.channel, msg.conversation_id, msg.run_id)
            with bind_origin(origin):
                outbound = await self.process(msg)
                await self.bus.publish_outbound(outbound)
                outbound_published = True
                if outbound.status == "completed":
                    await self._handle_memory_decision(msg, outbound)
        except ApprovalStopped as exc:
            await self.bus.publish_outbound(OutboundMessage(
                channel=msg.channel, conversation_id=msg.conversation_id,
                run_id=msg.run_id, content=str(exc), status="cancelled",
            ))
        except asyncio.CancelledError:
            if not outbound_published:
                await self.bus.publish_outbound(OutboundMessage(
                    channel=msg.channel, conversation_id=msg.conversation_id,
                    run_id=msg.run_id, content="本次请求已取消。", status="cancelled",
                ))
            raise
        except Exception as e:
            logger.exception("Agent 处理消息失败")
            if not outbound_published:
                await self.bus.publish_outbound(OutboundMessage(
                    channel=msg.channel, conversation_id=msg.conversation_id,
                    run_id=msg.run_id, content=f"本次请求处理失败，请稍后重试，失败原因为{e}", status="failed",
                ))
        finally:
            try:
                await self.bus.complete(msg)
            finally:
                self._slots.release()

    async def _handle_memory_decision(
        self, msg: InboundMessage, outbound: OutboundMessage
    ) -> None:
        """将记忆决策逻辑委托给 MemoryDecisionHandler。"""
        try:
            await self._memory_decision.decide_and_apply(
                user_message=msg.content,
                assistant_response=outbound.content,
                conversation_key=msg.conversation_key,
                chat_id=msg.conversation_id,
                enqueue_cache=self.cache_bus.enqueue,
            )
        except Exception as exc:
            logger.info("记忆决策问题是：", exc_info=exc)

    def stop(self) -> None:
        self.running = False


# 兼容已有导入；新代码使用 AgentWorker。
AgentLoop = AgentConsumeLoop
