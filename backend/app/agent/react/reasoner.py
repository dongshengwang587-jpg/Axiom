import asyncio
import logging
import random
from typing import Any, TypedDict

from app.agent.llm.errors import NonRetryableLLMError, RetryableLLMError
from app.agent.llm.provider import MessageBuilder
from app.agent.llm.types import LLMResponse

logger = logging.getLogger(__name__)

class ReasonerResult(TypedDict):
    content: dict[str, Any]
    tool_calls: dict[str, Any]
    reasoning_content: str

class Reasoner:
    def __init__(
        self,
        provider: MessageBuilder,
        max_retries: int = 2,
        retry_base_delay: float = 1.0,
        retry_max_delay: float = 8.0,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must not be negative")
        if retry_base_delay < 0:
            raise ValueError("retry_base_delay must not be negative")
        if retry_max_delay < retry_base_delay:
            raise ValueError("retry_max_delay must be at least retry_base_delay")

        self.provider = provider
        self.max_retries = max_retries
        self.retry_base_delay = retry_base_delay
        self.retry_max_delay = retry_max_delay

    def _retry_delay(self, attempt: int) -> float:
        delay = min(
            self.retry_base_delay * (2**attempt),
            self.retry_max_delay,
        )
        return min(
            delay * random.uniform(0.8, 1.2),
        self.retry_max_delay,)

    async def run(
        self,
        context: list[dict[str, Any]],
        tools:list[dict[str, Any]],
        response_format:dict[str, Any],
    ) -> LLMResponse:
        """执行任务思考"""
        while True:
            for attempt in range(self.max_retries + 1):
                try:
                    return await self.provider.chat(context, tools,response_format)

                except RetryableLLMError as exc:
                    error = exc
                except NonRetryableLLMError:
                    raise

                if attempt >= self.max_retries:
                    break

                delay = self._retry_delay(attempt)
                logger.warning(
                    "Retryable LLM error: attempt=%d/%d delay=%.2fs error=%s",
                    attempt + 1,
                    self.max_retries + 1,
                    delay,
                    type(error).__name__,
                )
                await asyncio.sleep(delay)
