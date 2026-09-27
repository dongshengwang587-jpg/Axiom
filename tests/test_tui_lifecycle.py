from __future__ import annotations

import asyncio

from textual.css.query import NoMatches

from app.bus.events import OutboundMessage
from app.tui.app import TrainingAgentTUI


class UnmountedApp:
    def query_one(self, *args, **kwargs):
        raise NoMatches("widget tree is not mounted")


def test_refresh_page_selector_ignores_unmounted_widget_tree() -> None:
    asyncio.run(TrainingAgentTUI._refresh_page_selector(UnmountedApp()))  # type: ignore[arg-type]


class ConversationServiceSpy:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str, str]] = []

    async def add_message(self, conversation_id: str, role: str, content: str) -> None:
        self.messages.append((conversation_id, role, content))


class IndicatorStub:
    def remove_class(self, class_name: str) -> None:
        pass

    def update(self, content: str) -> None:
        pass


class SwitchedConversationApp:
    def __init__(self) -> None:
        self._conv_id = "current-chat"
        self._conv_service = ConversationServiceSpy()
        self._pending_conversations = {"current-chat", "original-chat"}
        self.conversations_reloaded = False
        self.ui_refreshed = False

    async def _load_conversations(self) -> None:
        self.conversations_reloaded = True

    def _refresh_active_conversation_ui(self) -> None:
        self.ui_refreshed = True


def test_agent_reply_stays_with_original_conversation_after_switch() -> None:
    app = SwitchedConversationApp()
    reply = OutboundMessage(
        channel="tui",
        chat_id="original-chat",
        content="original reply",
    )

    asyncio.run(TrainingAgentTUI._on_agent_message(app, reply))  # type: ignore[arg-type]

    assert app._conv_service.messages == [
        ("original-chat", "assistant", "original reply")
    ]
    assert app.conversations_reloaded is True
    assert app._pending_conversations == {"current-chat"}
    assert app.ui_refreshed is True


class InputStub:
    def __init__(self, value: str = "") -> None:
        self.value = value


class DraftApp:
    def __init__(self) -> None:
        self._conv_id = "chat-a"
        self._drafts: dict[str, str] = {}
        self.input_widget = InputStub("draft for A")

    def query_one(self, selector, widget_type):
        assert selector == "#user-input"
        return self.input_widget


def test_drafts_are_saved_for_the_conversation_being_left() -> None:
    app = DraftApp()

    TrainingAgentTUI._save_current_draft(app)  # type: ignore[arg-type]
    app._conv_id = "chat-b"
    TrainingAgentTUI._restore_draft(app, "chat-b")  # type: ignore[arg-type]

    assert app._drafts == {"chat-a": "draft for A"}
    assert app.input_widget.value == ""


class RichLogStub:
    def __init__(self) -> None:
        self.contents: list[str] = []
        self.cleared = False

    def clear(self) -> None:
        self.cleared = True

    def write(self, content: str) -> None:
        self.contents.append(content)


class SendApp:
    def __init__(self, *, pending: bool = False) -> None:
        self._conv_id = "chat-a"
        self._pending_conversations = {"chat-a"} if pending else set()
        self._drafts = {"chat-a": "question"}
        self._conversation_has_messages = False
        self.input_widget = InputStub("question")
        self.message_view = RichLogStub()
        self.indicator = IndicatorStub()
        self._conv_service = ConversationServiceSpy()
        self.queued_messages = []
        self.ui_refreshed = False
        self._bus = object()

    def query_one(self, selector, widget_type):
        if selector == "#user-input":
            return self.input_widget
        if selector == "#message-view":
            return self.message_view
        if selector == "#thinking-indicator":
            return self.indicator
        raise AssertionError(f"Unexpected selector: {selector}")

    def _refresh_active_conversation_ui(self) -> None:
        self.ui_refreshed = True

    def run_worker(self, coroutine) -> None:
        self.queued_messages.append(coroutine)
        coroutine.close()


def test_send_marks_only_the_current_conversation_as_pending() -> None:
    app = SendApp()
    app._bus = type("Bus", (), {"publish_inbound": lambda self, message: _empty()})()

    asyncio.run(TrainingAgentTUI._handle_send(app))  # type: ignore[arg-type]

    assert app._pending_conversations == {"chat-a"}
    assert app._drafts == {}
    assert app.input_widget.value == ""
    assert app._conv_service.messages == [("chat-a", "user", "question")]
    assert len(app.queued_messages) == 1


def test_pending_conversation_keeps_the_unsent_input_as_a_draft() -> None:
    app = SendApp(pending=True)

    asyncio.run(TrainingAgentTUI._handle_send(app))  # type: ignore[arg-type]

    assert app.input_widget.value == "question"
    assert app._conv_service.messages == []
    assert app.queued_messages == []


async def _empty() -> None:
    return None
