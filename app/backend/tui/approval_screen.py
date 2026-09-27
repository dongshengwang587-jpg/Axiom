from __future__ import annotations

import json
from collections.abc import Awaitable,Callable
from typing import Any

from rich.markup import escape as escape_markup
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from app.agent.domain.approval import ToolApproval


ApprovalAction = Callable[[str], Awaitable[dict[str, Any]]]
ApprovalLoader = Callable[[], Awaitable[list[ToolApproval]]]


class ApprovalItem(Static):
    """A pending approval request with explicit approve and reject actions."""

    DEFAULT_CSS = """
    ApprovalItem {
        height: auto;
        margin: 0 0 1 0;
        padding: 1 2;
        border: solid #303849;
        background: #181d27;
        color: #d1d5db;
    }
    ApprovalItem .approval-actions {
        height: 3;
        align: right middle;
    }
    ApprovalItem Button {
        width: 12;
        margin-left: 1;
    }
    """

    def __init__(self, approval: ToolApproval) -> None:
        super().__init__()
        self.approval = approval

    def compose(self) -> ComposeResult:
        arguments = json.dumps(
            self.approval.arguments or {}, ensure_ascii=False, default=str
        )
        created_at = self.approval.created_at or "-"
        details = (
            f"[bold]操作：[/] {escape_markup(self.approval.tool_name)}\n"
            f"[bold]说明：[/] {escape_markup(self.approval.summary)}\n"
            f"[bold]会话：[/] {escape_markup(self.approval.conversation_id)}\n"
            f"[bold]到期：[/] {escape_markup(self.approval.expires_at)}\n"
            f"[bold]参数：[/] {escape_markup(arguments)}\n"
            f"[bold]申请时间：[/] {escape_markup(created_at)}\n"
            f"[bold]状态：[/] {escape_markup(self.approval.status)}"
        )
        yield Static(details, markup=True)
        with Horizontal(classes="approval-actions"):
            yield Button("拒绝", classes="reject-approval", variant="error")
            yield Button("批准", classes="approve-approval", variant="success")


class ApprovalConfirmScreen(ModalScreen[bool]):
    """Require an explicit second click before approving a control request."""

    DEFAULT_CSS = """
    ApprovalConfirmScreen {
        align: center middle;
        background: #090b10 75%;
    }
    #approval-confirm-dialog {
        width: 64;
        height: auto;
        padding: 1 2;
        border: thick #f59e0b;
        background: #171b24;
    }
    #approval-confirm-actions {
        height: 3;
        align: right middle;
        margin-top: 1;
    }
    #approval-confirm-actions Button {
        width: 12;
        margin-left: 1;
    }
    """

    def __init__(self, approval: ToolApproval) -> None:
        super().__init__()
        self._approval = approval

    def compose(self) -> ComposeResult:
        details = (
            "[bold]确认批准[/]\n\n"
            f"操作：{escape_markup(self._approval.tool_name)}\n"
            f"会话：{escape_markup(self._approval.conversation_id)}\n\n"
            "确认后将按审批卡片中的参数执行本次操作。"
        )
        with VerticalScroll(id="approval-confirm-dialog"):
            yield Static(details, markup=True)
            with Horizontal(id="approval-confirm-actions"):
                yield Button("取消", id="cancel-approval")
                yield Button("确认", id="confirm-approval", variant="warning")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "confirm-approval":
            self.dismiss(True)
        elif event.button.id == "cancel-approval":
            self.dismiss(False)


class ApprovalPage(Vertical):
    """Standalone approval page backed by the application's ApprovalService."""

    DEFAULT_CSS = """
    ApprovalPage {
        width: 100%;
        height: 100%;
        padding: 1 3;
        background: #0f1117;
    }
    #approval-dialog {
        width: 100%;
        height: 100%;
        padding: 1 2;
        border: none;
        background: #0f1117;
    }
    #approval-header {
        height: 3;
        text-style: bold;
        color: #f3f4f6;
        content-align: center middle;
    }
    #approval-list {
        height: 1fr;
    }
    #approval-status {
        height: auto;
        min-height: 1;
        color: #94a3b8;
    }
    """

    def __init__(
        self,
        *,
        load_pending: ApprovalLoader,
        approve: ApprovalAction,
        reject: ApprovalAction,
        on_changed: Callable[[], Awaitable[None]] | None = None,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self._load_pending = load_pending
        self._approve = approve
        self._reject = reject
        self._on_changed = on_changed

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="approval-dialog"):
            yield Static("待审批请求", id="approval-header")
            yield VerticalScroll(id="approval-list")
            yield Static("", id="approval-status")

    async def on_mount(self) -> None:
        await self.refresh_requests()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        item = event.button.parent
        while item is not None and not isinstance(item, ApprovalItem):
            item = item.parent
        if not isinstance(item, ApprovalItem):
            return

        is_approve = "approve-approval" in event.button.classes
        is_reject = "reject-approval" in event.button.classes
        if not is_approve and not is_reject:
            return

        if is_approve:
            self.app.push_screen(
                ApprovalConfirmScreen(item.approval),
                lambda confirmed: self._on_approval_confirmed(item, confirmed),
            )
            return

        self.run_worker(self._run_action(item, self._reject, "拒绝"))

    def _on_approval_confirmed(self, item: ApprovalItem, confirmed: bool | None) -> None:
        if confirmed:
            self.run_worker(self._run_action(item, self._approve, "批准"))

    async def _run_action(
        self,
        item: ApprovalItem,
        action: ApprovalAction,
        action_name: str,
    ) -> None:
        self._set_item_disabled(item, True)
        try:
            result = await action(item.approval.id)
        except Exception as exc:
            self._show_status(f"操作失败：{exc}", error=True)
            self._set_item_disabled(item, False)
            return

        if not result.get("success"):
            error = result.get("error", "未知审批错误")
            self._show_status(f"操作失败：{error}", error=True)
            await self.refresh_requests()
            return

        self._show_status(
            f"请求 {item.approval.id[:8]} 已{action_name}。", error=False
        )
        await self.refresh_requests()
        if self._on_changed is not None:
            self.call_after_refresh(self._on_changed)

    async def refresh_requests(self) -> None:
        container = self.query_one("#approval-list", VerticalScroll)
        await container.remove_children()
        try:
            approvals = await self._load_pending()
        except Exception as exc:
            self._show_status(f"无法加载审批请求：{exc}", error=True)
            return

        if not approvals:
            await container.mount(Static("暂无待审批请求。"))
            return
        await container.mount(*(ApprovalItem(approval) for approval in approvals))

    def _show_status(self, message: str, *, error: bool) -> None:
        status = self.query_one("#approval-status", Static)
        status.update(escape_markup(message))
        status.styles.color = "red" if error else "green"

    @staticmethod
    def _set_item_disabled(item: ApprovalItem, disabled: bool) -> None:
        for button in item.query(Button):
            button.disabled = disabled
