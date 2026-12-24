from __future__ import annotations

import asyncio
from tkinter import filedialog

from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.css.query import NoMatches
from textual.timer import Timer
from textual.widgets import Button, Footer, Input, ListItem, ListView, RichLog, Select, Static

import logging

from rich.markdown import Markdown
from rich.markup import escape as escape_markup
import tkinter as tk

from app.agent.bus.events import ApprovalEvent, ToolCallEvent, InboundMessage, OutboundEvent
from app.agent.bus.queue import MessageBus
from app.agent.looping.core import AgentConsumeLoop
from app.agent.services.conversation import ConversationService
from app.agent.bootstrap.app import AppRuntime
from app.agent.services.approval import ApprovalService
from app.entrance.tui.approval_screen import ApprovalPage

logger = logging.getLogger(__name__)


SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


class TrainingAgentTUI(App):
    TITLE = "Training Agent"

    CSS = """
    Screen {
        background: #0f1117;
        color: #e5e7eb;
    }

    Header {
        display: none;
    }

    #workspace {
        height: 1fr;
        background: #0f1117;
    }

    /* ── sidebar ────────────────────────────────────── */

    #sidebar {
        width: 30;
        padding: 1 1;
        border-right: solid #252b38;
        background: #141821;
    }

    #sidebar-header {
        padding: 1 2;
        height: 3;
        background: $primary 15%;
        border-bottom: solid $primary 30%;
        text-style: bold;
        color: $text;
        content-align: center middle;
    }

    #page-selector {
        width: 1fr;
        height: 3;
        margin: 0 0 1 0;
        border: none;
        background: #202530;
        color: #f3f4f6;
    }

    #page-selector > SelectCurrent,
    #page-selector:focus > SelectCurrent {
        border: none;
        padding: 0 2;
        background: #202530;
    }

    #page-selector > SelectCurrent > #label {
        text-style: bold;
        color: #ffffff;
    }

    #conv-list {
        height: 1fr;
        padding: 0;
        background: #141821;
        scrollbar-background: #141821;
        scrollbar-color: #3b4458;
    }

    #conv-list > ListItem {
        height: 2;
        margin: 0;
        padding: 0 1;
        border: none;
        background: #141821;
        color: #cbd5e1;
        content-align: left middle;
    }

    #conv-list > ListItem > Static {
        width: 100%;
    }

    #conv-list > ListItem:hover {
        background: #202530;
    }

    #conv-list > ListItem.--highlight,
    #conv-list > ListItem.--highlighted {
        background: #263246;
        color: #f8fafc;
        border-left: thick #60a5fa;
    }

    #recent-label {
        height: 2;
        padding: 0 1;
        margin-top: 1;
        color: #727b8e;
        text-style: bold;
        content-align: left middle;
    }

    #sidebar-footer {
        height: 3;
        padding: 0;
        border-top: solid #252b38;
    }

    #runtime-status {
        width: 100%;
        height: 3;
        padding: 0 1;
        color: #6ee7b7;
        content-align: left middle;
    }

    #new-chat {
        width: 100%;
        height: 3;
        margin: 0;
        border: none;
        background: #141821;
        color: #e5e7eb;
        text-align: left;
    }

    #new-chat:hover {
        background: #202530;
        border: none;
    }

    /* ── right panel ────────────────────────────────── */

    #right-panel {
        width: 1fr;
        height: 100%;
        background: #0f1117;
        padding: 0 2 0 1;
        align: left top;
    }

    #chat-page {
        width: 100%;
        height: 100%;
        background: #0f1117;
    }

    #approval-page, #exception-page {
        width: 100%;
        height: 100%;
        display: none;
    }

    #exception-page {
        padding: 1 3;
    }

    #exception-header {
        height: 3;
        text-style: bold;
        color: #f3f4f6;
        content-align: center middle;
    }

    #exception-empty {
        height: 1fr;
        color: #94a3b8;
        content-align: center middle;
    }

    #exception-view {
        height: 1fr;
        display: none;
    }

    #chat-header {
        width: 100%;
        height: 3;
        padding: 0;
        border-bottom: solid #252b38;
        background: #11151d;
        color: #f3f4f6;
        text-style: bold;
        text-align: center;
        content-align: center middle;
    }

    #chat-column {
        width: 100%;
        height: 1fr;
        background: #0f1117;
        align: center top;
    }

    #message-view {
        height: 1fr;
        padding: 2 2 1 2;
        overflow-y: auto;
        scrollbar-gutter: stable;
        background: #0f1117;
        color: #d1d5db;
        scrollbar-background: #0f1117;
        scrollbar-color: #303849;
    }

    #thinking-indicator {
        height: auto;
        margin: 0 3;
        padding: 1 2;
        color: #93c5fd;
        background: #161d2a;
        text-style: italic;
        display: none;
    }

    #thinking-indicator.--visible {
        display: block;
    }

    /* ── input area ─────────────────────────────────── */

    #input-area {
        width: 98%;
        height: 3;
        margin: 0 0 1 0;
        offset: 0 1;
        padding: 0 1;
        border: round #303849;
        background: #181d27;
    }

    #input-row {
        height: 1;
        align: center middle;
    }

    #user-input {
        width: 1fr;
        height: 1;
        padding: 0 1;
        border: none;
        background: #181d27;
        color: #f3f4f6;
        content-align: left middle;
    }

    #user-input:focus {
        border: none;
    }

    #send-btn {
        width: 3;
        height: 1;
        margin-left: 1;
        border: none;
        background: #2563eb;
        color: #ffffff;
    }
    #upload-btn {
        width: 2;
        height: 1;
        margin-left: 1;
        border: none;
        background: #2563eb;
        color: #ffffff;
    }

    #send-btn:hover {
        background: #3b82f6;
    }

    #input-hint {
        display: none;
    }

    /* ── footer ─────────────────────────────────────── */

    Footer {
        display: none;
    }

    Footer > .footer--key {
        background: $primary 20%;
        color: $text;
    }
    """

    def __init__(self, runtime: AppRuntime) -> None:
        super().__init__()
        self._runtime = runtime
        self._conv_id: str = ""
        self._agent_worker: AgentConsumeLoop = runtime.agent_consume_loop
        self._bus: MessageBus = runtime.bus
        self._exception_task: asyncio.Task[None] | None = None
        self._exception_count: int = 0
        self._conv_service: ConversationService = runtime.conversation_service
        self._approval_service: ApprovalService = runtime.approval_service
        self._conversation_has_messages: bool = False
        self._spinner_frame: int = 0
        self._spinner_timer: Timer | None = None
        self._approval_timer: Timer | None = None
        self._drafts: dict[str, str] = {}
        self._pending_conversations: set[str] = set()

    def compose(self) -> ComposeResult:
        # 创建主容器 Horizontal代表子组件横向排列
        with Horizontal(id="workspace"):
            # ── sidebar ──
            #  左侧创建垂直主容器
            with Vertical(id="sidebar"):
                yield Select(
                    [("对话", "chat"), ("审批 (0)", "approvals"), ("异常 (0)", "exception")],
                    value="chat",
                    allow_blank=False,
                    id="page-selector",
                )
                yield Button("＋  新建对话", id="new-chat")
                yield Static("最近", id="recent-label")
                yield ListView(id="conv-list")
                with Container(id="sidebar-footer"):
                    yield Static("●  本地运行", id="runtime-status")

            # 右侧创建垂直主容器
            # ── right panel ──
            with Vertical(id="right-panel"):
                with Vertical(id="chat-page"):
                    yield Static("模型训练管理助手", id="chat-header")
                    with Vertical(id="chat-column"):
                        yield RichLog(
                            id="message-view",
                            highlight=True,
                            markup=True,
                            wrap=True,
                            min_width=0,
                            max_lines=10_000,
                        )
                        yield Static("", id="thinking-indicator")
                        with Container(id="input-area"):
                            with Horizontal(id="input-row"):
                                yield Input(
                                    placeholder="向训练助手发送消息...",
                                    id="user-input",
                                )
                                yield Button(label="上传",id="upload-btn", variant="primary")
                                yield Button("发送", id="send-btn", variant="primary")
                            yield Static("按 Enter 发送", id="input-hint")
                yield ApprovalPage(
                    load_pending=lambda: self._approval_service.list_pending(channel="tui"),
                    approve=lambda approval_id: self._approval_service.approve(
                        approval_id, approved_by="tui-user"
                    ),
                    reject=lambda approval_id: self._approval_service.reject(
                        approval_id, approved_by="tui-user"
                    ),
                    on_changed=self._refresh_page_selector,
                    id="approval-page",
                )
                with Vertical(id="exception-page"):
                    yield Static("异常记录", id="exception-header")
                    yield Static(
                        "暂无异常记录",
                        id="exception-empty",
                    )
                    yield RichLog(
                        id="exception-view",
                        markup=False,
                        highlight=False,
                        wrap=True,
                        max_lines=10_000,
                    )
        yield Footer()

    async def on_mount(self) -> None:
        self._bus.subscribe_outbound("tui", self._on_agent_message)
        self._bus.subscribe_outbound("monitor", self._on_monitor_alert)
        await self._runtime.start()
        # self._exception_task = asyncio.create_task(
        #     self._consume_exceptions(),
        #     name="tui-exception-consumer",
        # )

        self._approval_timer = self.set_interval(3.0, self._refresh_page_selector)
        self.call_after_refresh(self._refresh_page_selector)

        recent = await self._conv_service.list_recent(limit=50)
        latest_non_empty = None
        for conv in recent:
            if await self._conv_service.list_messages(conv.id):
                latest_non_empty = conv
                break
        if latest_non_empty is not None:
            await self._switch_conversation(latest_non_empty.id)
            await self._load_conversations()
        else:
            self._show_no_conversation()
            await self._load_conversations()

    async def on_unmount(self) -> None:
        self._stop_spinner()
        if self._approval_timer is not None:
            self._approval_timer.stop()
            self._approval_timer = None
        if self._exception_task is not None:
            self._exception_task.cancel()
            await asyncio.gather(self._exception_task, return_exceptions=True)
            self._exception_task = None
        await self._runtime.close()

    # ── handlers ─────────────────────────────────────────────────────────

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "send-btn":
            try:
                await self._handle_send()
            except Exception as e:
                logger.info(e)
        elif event.button.id == "new-chat":
            await self._new_conversation()
        elif event.button.id == "upload-btn":
            logger.info("收到上传按钮点击")
            # to_thread() 解决的是同步操作占用事件循环的问题，run_worker() 解决的是事件处理函数一直等待任务结束的问题。
            self.run_worker(
                self._handle_upload(),
                group="file-upload",
            )

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "page-selector":
            return
        if isinstance(event.value, str) and event.value in {"chat", "approvals", "exception"}:
            self._show_page(event.value)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        await self._handle_send()

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.item is not None and hasattr(event.item, "conv_id"):
            await self._switch_conversation(event.item.conv_id)

    # ── send / receive flow ──────────────────────────────────────────────

    async def _handle_send(self) -> None:
        conv_id = self._conv_id
        if not conv_id or conv_id in self._pending_conversations:
            return
        # 获取输入框及对应文本
        inp = self.query_one("#user-input", Input)
        # 读取输入内容，并去掉首尾空白
        content = inp.value.strip()
        # 空输入直接返回
        if not content:
            return
        self._pending_conversations.add(conv_id)
        self._refresh_active_conversation_ui()
        # 把inp赋值为空
        inp.value = ""

        msg_view = self.query_one("#message-view", RichLog)
        if not self._conversation_has_messages:
            msg_view.clear()
            self._conversation_has_messages = True
        msg_view.write(f"\n[bold #93c5fd]你[/]\n{escape_markup(content)}\n")

        try:
            await self._conv_service.add_message(conv_id, "user", content)
        except Exception:
            self._pending_conversations.discard(conv_id)
            self._refresh_active_conversation_ui()
            logger.exception("保存用户消息失败")
            raise

        indicator = self.query_one("#thinking-indicator", Static)
        indicator.update(f"  {SPINNER_FRAMES[0]}  训练助手正在思考……")
        self._drafts.pop(conv_id, None)
        msg = InboundMessage(channel="tui", sender="user", conversation_id=conv_id, content=content)
        self.run_worker(self._bus.publish_inbound(msg))

    async def _on_agent_message(self, msg: OutboundEvent) -> None:
        if isinstance(msg, ToolCallEvent):
            return  # Web 展示工具过程，TUI 不把过程事件保存为最终回复。
        if isinstance(msg, ApprovalEvent):
            # 只刷新审批界面，不存为聊天回复，也不解除当前会话的运行状态。
            await self.query_one("#approval-page", ApprovalPage).refresh_requests()
            await self._refresh_page_selector()
            if msg.event_type == "approval_requested":
                self.notify(f"工具 {msg.approval['tool_name']} 等待批准，请打开左侧审批页面。", timeout=8)
            return
        try:
            await self._conv_service.add_message(msg.conversation_id, "assistant", msg.content)
            await self._load_conversations()

            # The user may switch conversations while the agent is processing.
            # Persist the reply to its original chat, but render it only when that
            # conversation is still the page currently being viewed.
            if msg.conversation_id != self._conv_id:
                return

            await self._render_conversation_messages(msg.conversation_id)
        except Exception as exc:
            if msg.conversation_id != self._conv_id:
                return
            logger.exception("_on_agent_message 显示消息失败")
            try:
                indicator = self.query_one("#thinking-indicator", Static)
                indicator.remove_class("--visible")
                indicator.update("")
                msg_view = self.query_one("#message-view", RichLog)
                msg_view.write(f"\n[bold red]错误：{escape_markup(str(exc))}[/]\n")
            except Exception:
                pass

        finally:
            self._pending_conversations.discard(msg.conversation_id)
            try:
                self._refresh_active_conversation_ui()
            except Exception:
                logger.exception("刷新会话发送状态失败")

    async def _on_monitor_alert(self, msg) -> None:
        try:
            msg_view = self.query_one("#message-view", RichLog)
            safe = escape_markup(msg.content)
            msg_view.write(f"\n[bold red]监控告警[/]\n{safe}\n")
        except Exception:
            logger.exception("_on_monitor_alert 显示告警失败")

    # async def _consume_exceptions(self) -> None:
    #     """持续显示异常消息；计数为本次运行累计展示的条数。"""
    #     while True:
    #         result = await self._exception_bus.consume_exception_results()
    #         try:
    #             self.query_one("#exception-empty", Static).display = False
    #             view = self.query_one("#exception-view", RichLog)
    #             view.display = True
    #             view.write(
    #                 f"实验：{result.experiment_id}\n"
    #                 f"会话：{result.conversation_id}\n"
    #                 f"异常：{result.exception_type}\n"
    #                 f"建议：{result.exception_suggestion}\n"
    #                 "────────────────────────"
    #             )
    #             self._exception_count += 1
    #             await self._refresh_page_selector()
    #         except Exception:
    #             logger.exception("显示异常消息失败")

    def _spin_thinking(self) -> None:
        self._spinner_frame = (self._spinner_frame + 1) % len(SPINNER_FRAMES)
        icon = SPINNER_FRAMES[self._spinner_frame]
        self.query_one("#thinking-indicator", Static).update(f"  {icon}  训练助手正在思考……")

    def _show_page(self, page: str) -> None:
        chat_page = self.query_one("#chat-page", Vertical)
        approval_page = self.query_one("#approval-page", ApprovalPage)
        exception_page = self.query_one("#exception-page", Vertical)
        chat_page.display = page == "chat"
        approval_page.display = page == "approvals"
        exception_page.display = page == "exception"
        if page == "approvals":
            self.call_after_refresh(approval_page.refresh_requests)

    async def _refresh_page_selector(self) -> None:
        try:
            selector = self.query_one("#page-selector", Select)
        except NoMatches:
            # 定时器或审批回调可能恰好发生在组件挂载前或卸载期间。
            return
        try:
            count = len(await self._approval_service.list_pending(channel="tui"))
            approval_label = f"审批 ({count})"
        except Exception:
            logger.exception("Failed to refresh pending approval count")
            approval_label = "审批 (!)"
        current_value = selector.value
        # 刷新数量时保留当前页面，不触发临时选项变化产生的切换事件。
        with selector.prevent(Select.Changed):
            selector.set_options(
                [
                    ("对话", "chat"),
                    (approval_label, "approvals"),
                    (f"异常 ({self._exception_count})", "exception"),
                ]
            )
            selector.value = (
                current_value
                if current_value in {"chat", "approvals", "exception"}
                else "chat"
            )

    # ── conversation management ──────────────────────────────────────────

    async def _new_conversation(self) -> None:
        conv = await self._conv_service.get_or_create(None, "新对话")
        await self._switch_conversation(conv.id)
        await self._load_conversations()

    async def _switch_conversation(self, conv_id: str) -> None:
        previous_conv_id = self._conv_id
        self._save_current_draft()
        self._conv_id = conv_id
        self._restore_draft(conv_id)

        if previous_conv_id and previous_conv_id != conv_id:
            await self._conv_service.cleanup_workspace_if_empty(previous_conv_id)

        await self._render_conversation_messages(conv_id)

        if self._conv_id != conv_id:
            return

        self.sub_title = f"Session: {conv_id[:8]}..."
        self._highlight_sidebar(conv_id)
        self._refresh_active_conversation_ui()

    async def _render_conversation_messages(self, conv_id: str) -> None:
        messages = await self._conv_service.list_messages(conv_id)

        if self._conv_id != conv_id:
            return

        msg_view = self.query_one("#message-view", RichLog)
        msg_view.clear()

        self._conversation_has_messages = bool(messages)
        if messages:
            for msg in messages:
                if msg.role == "user":
                    msg_view.write(f"\n[bold #93c5fd]你[/]\n{escape_markup(msg.content)}\n")
                else:
                    msg_view.write("\n[bold #86efac]训练助手[/]")
                    msg_view.write(Markdown(msg.content))
                    msg_view.write("")
        else:
            msg_view.write(
                "\n\n[bold #f3f4f6]训练助手[/]\n"
                "[#94a3b8]查询实验、追踪指标、诊断异常，或申请执行训练控制操作。[/]\n\n"
                "[#64748b]你可以问：为什么 exp_demo_overfit 的验证损失持续上升？[/]"
            )
    def _show_no_conversation(self) -> None:
        self._save_current_draft()
        self._conv_id = ""
        self._conversation_has_messages = False
        msg_view = self.query_one("#message-view", RichLog)
        msg_view.clear()
        msg_view.write(
            "\n\n[bold #f3f4f6]模型训练管理助手[/]\n"
            "[#94a3b8]点击左侧“新建对话”开始使用。[/]"
        )
        self.query_one("#user-input", Input).value = ""
        self._refresh_active_conversation_ui()

    async def _load_conversations(self) -> None:
        convs = await self._conv_service.list_recent(limit=50, include_empty=True)

        list_view = self.query_one("#conv-list", ListView)
        await list_view.clear()
        for conv in convs:
            if conv.id != self._conv_id and not await self._conv_service.list_messages(conv.id):
                continue
            label = conv.title or "未命名对话"
            if label == "New conversation":
                label = "新对话"
            label = label[:35]
            item = ListItem(Static(escape_markup(label)))
            item.conv_id = conv.id  # type: ignore[attr-defined]
            await list_view.append(item)

    def _highlight_sidebar(self, conv_id: str) -> None:
        list_view = self.query_one("#conv-list", ListView)
        for i, item in enumerate(list_view.children):
            if hasattr(item, "conv_id") and item.conv_id == conv_id:  # type: ignore[attr-defined]
                list_view.index = i
                break

    def _start_spinner(self) -> None:
        if self._spinner_timer is not None:
            return

        self._spinner_frame = 0
        self.query_one("#thinking-indicator", Static).update(SPINNER_FRAMES[0])
        self._spinner_timer = self.set_interval(0.1, self._spin_thinking)

    def _stop_spinner(self) -> None:
        if self._spinner_timer is not None:
            self._spinner_timer.stop()
            self._spinner_timer = None

    def _refresh_active_conversation_ui(self) -> None:
        has_conversation = bool(self._conv_id)
        is_pending = self._conv_id in self._pending_conversations

        input_widget = self.query_one("#user-input", Input)
        send_button = self.query_one("#send-btn", Button)
        indicator = self.query_one("#thinking-indicator", Static)

        input_widget.disabled = not has_conversation
        send_button.disabled = not has_conversation or is_pending

        if is_pending:
            indicator.add_class("--visible")
            self._start_spinner()
        else:
            indicator.remove_class("--visible")
            indicator.update("")
            self._stop_spinner()

    def _restore_draft(self, conv_id: str) -> None:
        input_widget = self.query_one("#user-input", Input)
        input_widget.value = self._drafts.get(conv_id, "")

    def _save_current_draft(self) -> None:
        if not self._conv_id:
            return

        input_widget = self.query_one("#user-input", Input)
        if input_widget.value:
            self._drafts[self._conv_id] = input_widget.value
        else:
            self._drafts.pop(self._conv_id, None)

    ## ── file upload ──────────────────────────────────────────
    @staticmethod
    def choose_file() -> str:
        logger.info("开始创建 Tk 窗口")
        root = tk.Tk()
        logger.info("Tk 窗口创建成功")

        root.withdraw()
        root.attributes("-topmost", True)

        try:
            logger.info("开始打开文件选择框")
            path = filedialog.askopenfilename(
                parent=root,
                title="选择上传文件",
            )
            logger.info("文件选择框已关闭")
            return path
        finally:
            root.destroy()

    async def _handle_upload(self) -> None:
        file_path = await asyncio.to_thread(self.choose_file)

        if not file_path:
            return  # 用户取消选择

        self.notify(f"已选择：{file_path}")

        # 后续在这里调用文件复制或上传服务
