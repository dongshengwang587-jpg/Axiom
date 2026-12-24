import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    UnprocessableEntityError,
)

from app.agent.config import Settings
from app.agent.llm.errors import (
    LLMAuthenticationError,
    LLMConnectionError,
    LLMPermissionError,
    LLMRateLimitError,
    LLMRequestError,
    LLMResponseError,
    LLMServerError,
    LLMTimeoutError,
)
from app.agent.llm.types import ToolCall, LLMResponse


class MessageBuilder(ABC):
    """消息格式适配器 — 每个模型提供商各自实现，将内部统一类型转为该提供商的协议格式。"""

    @abstractmethod
    def format_tools(self, tool_schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """将 Tool.to_schema() 原始输出转为该提供商要求的工具定义格式。"""
        ...

    @abstractmethod
    def build_initial_messages(self, system_content: str, user_content: str) -> list[dict[str, Any]]:
        """生成首轮对话消息列表。"""
        ...

    @abstractmethod
    def build_assistant_message(
        self, content: str | None, tool_calls: list[ToolCall] | None,reasoning_content: str | None = None
    ) -> dict[str, Any]:
        """将 LLM 的文本回复 + 工具调用打包为一条 assistant 消息。"""
        ...

    @abstractmethod
    def build_tool_result_message(self, tool_call_id: str, result_json: str) -> dict[str, Any]:
        """将工具执行结果打包为一条 tool 消息。"""
        ...

    @abstractmethod
    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], response_format: dict[str, Any] | None = None
    ) -> LLMResponse:
        """调用 LLM，返回归一化的 LLMResponse。"""
        ...

    async def close(self) -> None:
        """释放 provider 持有的异步资源；无资源的实现可沿用默认行为。"""
        return None

@dataclass
class ZhipuAiProvider(MessageBuilder):

    def format_tools(self, tool_schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        pass

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                   response_format: dict[str, Any] | None = None) -> LLMResponse:
        pass

    def build_assistant_message(self, content: str | None, tool_calls: list[ToolCall] | None,
                                reasoning_content: str | None = None) -> dict[str, Any]:
        pass

    def build_initial_messages(self, system_content: str, user_content: str) -> list[dict[str, Any]]:
        pass

    def build_tool_result_message(self, tool_call_id: str, result_json: str) -> dict[str, Any]:
        pass



@dataclass
class OpenAIProvider(MessageBuilder):
    model: str = ""
    api_key: str = ""
    base_url: str | None = None
    is_stream: bool = False
    sdk_max_retries: int = 0
    _client: AsyncOpenAI = field(init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    # 对象初始化完成后，建一个客户端保存在_client
    def __post_init__(self) -> None:
        self._client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            max_retries=self.sdk_max_retries,
        )

    # ------------------------------------------------------------------
    # MessageBuilder 实现
    # ------------------------------------------------------------------
    def format_tools(self, tool_schemas):
        return [{"type": "function", "function": s} for s in tool_schemas]

    def build_initial_messages(self, system_content, user_content):
        return [
            {"role": "system", "content": system_content},
            {"role": "user", "content": user_content},
        ]

    def build_assistant_message(self, content: str | None, tool_calls: list[ToolCall] | None,reasoning_content: str | None = None) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant"}
        if content:
            msg["content"] = content
        if reasoning_content is not None:
            msg["reasoning_content"] = reasoning_content
        if tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in tool_calls
            ]
        return msg

    def build_tool_result_message(self, tool_call_id, result_json):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result_json}

    async def chat(self, messages, tools, response_format=None):
        if self._closed:
            raise RuntimeError("OpenAIProvider has already been closed")

        try:
            response = await self._client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                response_format=response_format,
            )
        except APITimeoutError as exc:
            raise LLMTimeoutError("LLM provider request timed out") from exc
        except APIConnectionError as exc:
            raise LLMConnectionError("Unable to connect to the LLM provider") from exc
        except RateLimitError as exc:
            raise LLMRateLimitError("LLM provider rate limit exceeded") from exc
        except AuthenticationError as exc:
            raise LLMAuthenticationError("LLM provider authentication failed") from exc
        except PermissionDeniedError as exc:
            raise LLMPermissionError("LLM provider permission denied") from exc
        except (BadRequestError, NotFoundError, UnprocessableEntityError) as exc:
            raise LLMRequestError("LLM provider rejected the request") from exc
        except InternalServerError as exc:
            raise LLMServerError("LLM provider server error") from exc
        except APIStatusError as exc:
            if exc.status_code in {408, 409, 429} or exc.status_code >= 500:
                raise LLMServerError(
                    f"Temporary LLM provider HTTP error: {exc.status_code}"
                ) from exc
            raise LLMRequestError(
                f"Non-retryable LLM provider HTTP error: {exc.status_code}"
            ) from exc

        if not response.choices:
            raise LLMResponseError("LLM response contains no choices")

        msg = response.choices[0].message
        tcs: list[ToolCall] = []
        for tool_call in msg.tool_calls or []:
            try:
                arguments = json.loads(tool_call.function.arguments)
            except (json.JSONDecodeError, TypeError) as exc:
                raise LLMResponseError(
                    f"Invalid JSON arguments for tool {tool_call.function.name!r}"
                ) from exc
            if not isinstance(arguments, dict):
                raise LLMResponseError(
                    f"Arguments for tool {tool_call.function.name!r} must be a JSON object"
                )
            tcs.append(ToolCall(tool_call.id, tool_call.function.name, arguments))
        return LLMResponse(
            content=msg.content or "",
            tool_calls=tcs,
            reasoning_content=getattr(msg, "reasoning_content", None),
        )

    async def close(self) -> None:
        if self._closed:
            return
        await self._client.close()
        self._closed = True

    # ------------------------------------------------------------------
    # 兼容旧接口
    # ------------------------------------------------------------------

    def chat_stream(self):
        pass

    def any_to_dict(self,response: LLMResponse) -> dict:
        pass



def build_provider(settings: Settings) -> OpenAIProvider:
    return OpenAIProvider(
        model=settings.model,
        api_key=settings.openai_api_key or "",
        base_url=settings.base_url,
        is_stream=False,
        sdk_max_retries=0,
    )
