from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

RequestA = TypeVar("RequestA")
Messages = list[dict[str, Any]]


class ContextBuilder(ABC, Generic[RequestA]):
    """上下文构建器抽象类"""

    @abstractmethod
    async def build_context(
            self,
            prompt: str,
            *,
            request: RequestA,
    ) -> Messages:...
