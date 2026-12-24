"""仅修正大模型最终回复的 JSON 格式，不执行或重试 Agent 工具。"""

from __future__ import annotations

import json
from typing import Any

from jsonschema import ValidationError

from app.agent.llm.provider import MessageBuilder
from app.agent.llm.response_validator import LLMResponseValidator


class ResponseFormatRepairError(RuntimeError):
    """模型无法在限定次数内生成符合 Schema 的回复。"""


class ResponseFormatRepairer:
    """通过无工具调用的大模型请求修正最终回复格式。

    该类只负责格式转换，不重跑 AgentExecutor，也不执行工具。
    输入原回复若已符合 Schema，会直接原样返回；修正后也会先本地校验，
    只有校验通过才返回字符串。
    """

    _SYSTEM_PROMPT = """
你是 JSON 回复格式修正器。你的工作仅限于把给定回复整理为符合给定 JSON Schema 的一个 JSON 值。

约束：
1. 只输出 JSON，不要输出 Markdown、解释或代码围栏。
2. 只依据原始回复中的事实，不得编造、推断或改变任务结果。
3. 如果原始回复缺少满足 Schema 所需的事实，使用 Schema 允许的 null、空值或其他明确的未知表示；
   若无法在不编造事实的前提下满足 Schema，就保持最接近原意的 JSON 表达。
4. 不要建议、计划或执行任何操作；本请求不提供工具。
""".strip()

    def __init__(
        self,
        provider: MessageBuilder,
        *,
        validator: LLMResponseValidator | None = None,
        max_attempts: int = 1,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts 必须大于或等于 1")

        self.provider = provider
        self.validator = validator or LLMResponseValidator()
        self.max_attempts = max_attempts

    async def repair(
        self,
        response_schema: dict[str, Any] | bool,
        model_response: str,
        *,
        instructions: str | None = None,
    ) -> dict[str,Any]:
        """返回符合 Schema 的 json 数据；格式修正失败时抛出异常。

        Args:
            response_schema: 本地校验使用的 JSON Schema。
            model_response: AgentExecutor 已经完成工具调用后得到的最终文本。
            instructions: 可选的任务专属格式说明；不能用来扩展或改变 Schema。

        Raises:
            SchemaError: Schema 本身无效。
            TypeError: model_response 不是字符串。
            ResponseFormatRepairError: 修正结果仍不符合 Schema，或模型返回工具调用。
            Exception: Provider 调用异常原样向上传播。
        """
        try:
            data = self.validator.validate(response_schema, model_response)
            return data
        except (ValidationError, ValueError) as exc:
            last_error: Exception = exc

        candidate = model_response
        for attempt in range(1, self.max_attempts + 1):
            payload = {
                "response_schema": response_schema,
                "original_response": candidate,
                "validation_error": self._describe_error(last_error),
                "additional_instructions": instructions,
                "attempt": attempt,
                "max_attempts": self.max_attempts,
            }
            messages = self.provider.build_initial_messages(
                self._SYSTEM_PROMPT,
                json.dumps(payload, ensure_ascii=False),
            )

            # 格式修正阶段明确不提供工具，避免重放任务操作或产生新副作用。
            response = await self.provider.chat(
                messages=messages,
                tools=[],
                response_format=self._response_format_for(response_schema),
            )
            if response.tool_calls:
                raise ResponseFormatRepairError(
                    "格式修正请求返回了工具调用；为避免执行副作用，已拒绝该响应"
                )

            candidate = response.content
            try:
                data = self.validator.validate(response_schema, candidate)
                return data
            except (ValidationError, ValueError) as exc:
                last_error = exc

        raise ResponseFormatRepairError(
            f"格式修正失败：尝试 {self.max_attempts} 次后，回复仍不符合 Schema；"
            f"最后一次错误：{self._describe_error(last_error)}"
        ) from last_error

    @staticmethod
    def _response_format_for(
        response_schema: dict[str, Any] | bool,
    ) -> dict[str, str] | None:
        """仅当 Schema 明确要求 object 时使用 JSON Object 模式。

        通用 JSON Schema 也可能允许数组、字符串或任意 JSON 值，
        因此不能对所有 Schema 强制使用 object 模式。
        """
        if isinstance(response_schema, dict) and response_schema.get("type") == "object":
            return {"type": "json_object"}
        return None

    @staticmethod
    def _describe_error(error: Exception) -> str:
        if isinstance(error, ValidationError):
            return f"JSON 路径 {error.json_path}: {error.message}"
        return str(error)
