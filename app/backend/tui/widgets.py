from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static


class ConversationListItem(Horizontal):
    """侧边栏中的会话列表项。"""

    DEFAULT_CSS = """
    ConversationListItem {
        padding: 1 2;
        height: 3;
        border-bottom: solid $surface-lighten-1;
    }
    ConversationListItem.--highlight {
        background: $accent 20%;
    }
    ConversationListItem > #conv-title {
        width: 1fr;
        overflow: ellipsis;
    }
    ConversationListItem > #conv-date {
        color: $text-muted;
        width: auto;
    }
    """

    def __init__(self, conv_id: str, title: str, date: str = "") -> None:
        super().__init__()
        self.conv_id = conv_id
        self._title = title
        self._date = date

    def compose(self) -> ComposeResult:
        yield Static(self._title[:40], id="conv-title")
        yield Static(self._date, id="conv-date")


class ThinkingIndicator(Static):
    """Agent 处理中状态指示。"""

    DEFAULT_CSS = """
    ThinkingIndicator {
        color: $warning;
        padding: 1 2;
        height: auto;
        text-style: italic;
    }
    """

    _frame = 0
    _spinner = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def on_mount(self) -> None:
        self.set_interval(0.1, self._spin)

    def _spin(self) -> None:
        self._frame = (self._frame + 1) % len(self._spinner)
        self.update(f"{self._spinner[self._frame]} Agent is thinking...")


class ToolCallItem(Static):
    """工具调用追踪条目。"""

    DEFAULT_CSS = """
    ToolCallItem {
        padding: 0 2;
        height: 1;
        color: $text-muted;
    }
    ToolCallItem.--success {
        color: $success;
    }
    ToolCallItem.--failed {
        color: $error;
    }
    """

    def __init__(self, tool_name: str, duration_ms: int = 0, status: str = "success") -> None:
        icon = "OK" if status == "success" else "FAIL"
        super().__init__(f"  {icon}  {tool_name}  ({duration_ms}ms)")
        self.add_class("--success" if status == "success" else "--failed")
