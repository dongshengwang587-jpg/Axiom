"""由接入端提供的回复地址；嵌套 Agent 自动继承，模型不能指定。"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from collections.abc import Iterator


@dataclass(frozen=True)
class ExecutionOrigin:
    channel: str
    conversation_id: str
    run_id: str


current_origin: ContextVar[ExecutionOrigin | None] = ContextVar("execution_origin", default=None)


@contextmanager
def bind_origin(origin: ExecutionOrigin) -> Iterator[None]:
    token = current_origin.set(origin)
    try:
        yield
    finally:
        current_origin.reset(token)
