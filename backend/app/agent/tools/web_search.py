from __future__ import annotations

import json
from typing import Any

from app.agent.context import RunContext
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext


_MCP_URL = "https://mcp.exa.ai/mcp"
_DEFAULT_NUM_RESULTS = 8
_MAX_NUM_RESULTS = 20
_REQUEST_TIMEOUT_SECONDS = 25.0


class WebSearchTool(Tool):
    """通过 Exa 托管的 MCP 服务搜索网页，无需单独配置 API Key。"""

    name = "web_search"
    description = (
        "搜索网页以获取最新信息、资料来源和页面摘要。"
        "适用于需要外部事实或近期信息的问题；引用搜索结果时请直接将来源以 Markdown 行内链接 "
        "[来源标题](URL \"一句话摘要\") 紧跟在对应内容句末，不要在回复末尾集中列出裸链接清单。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "minLength": 1,
                "description": "要搜索的关键词或问题。",
            },
            "num_results": {
                "type": "integer",
                "minimum": 1,
                "maximum": _MAX_NUM_RESULTS,
                "default": _DEFAULT_NUM_RESULTS,
                "description": "返回结果数量，范围为 1 到 20，默认 8。",
            },
            "livecrawl": {
                "type": "string",
                "enum": ["fallback", "preferred"],
                "default": "fallback",
                "description": "是否优先抓取网页实时内容。",
            },
            "type": {
                "type": "string",
                "enum": ["auto", "fast", "deep"],
                "default": "auto",
                "description": "搜索模式：自动、快速或深入。",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    }

    async def execute(
        self,
        ctx: ToolContext,
        run_context: RunContext,
        query: str,
        num_results: int = _DEFAULT_NUM_RESULTS,
        livecrawl: str = "fallback",
        type: str = "auto",
        **kwargs: Any,
    ) -> dict[str, Any]:
        del ctx, run_context, kwargs

        query = query.strip()
        if not query:
            raise ValueError("搜索关键词不能为空")

        # Schema 会在 ToolRegistry 中校验范围；这里也限制直接调用时的取值。
        num_results = max(1, min(int(num_results), _MAX_NUM_RESULTS))

        try:
            import httpx
        except ImportError as exc:
            raise RuntimeError("网页搜索需要安装 httpx 依赖") from exc

        request_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "web_search_exa",
                "arguments": {
                    "query": query,
                    "numResults": num_results,
                    "livecrawl": livecrawl,
                    "type": type,
                },
            },
        }
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    _MCP_URL,
                    headers=headers,
                    json=request_body,
                )
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise RuntimeError("网页搜索请求超时，请稍后重试") from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                raise RuntimeError("外部网页搜索服务触发限流（HTTP 429），请勿在短时间内更换关键词或参数重试，应直接向用户说明检索服务受限")
            raise RuntimeError(
                f"网页搜索服务返回 HTTP {exc.response.status_code}"
            ) from exc
        except httpx.RequestError as exc:
            raise RuntimeError(f"无法连接网页搜索服务：{exc}") from exc

        rpc_response = _parse_mcp_response(response.text)
        if "error" in rpc_response:
            error = rpc_response["error"]
            if isinstance(error, dict):
                message = error.get("message", "未知 MCP 错误")
            else:
                message = str(error)
            raise RuntimeError(f"Exa 网页搜索失败：{message}")

        result = rpc_response.get("result")
        if not isinstance(result, dict):
            raise RuntimeError("网页搜索服务返回了无法识别的 MCP 响应")
        if result.get("isError"):
            message = _extract_text(result.get("content")) or "搜索工具执行失败"
            raise RuntimeError(f"Exa 网页搜索失败：{message}")

        structured_content = result.get("structuredContent")
        if structured_content is not None:
            search_results = structured_content
        else:
            search_text = _extract_text(result.get("content"))
            search_results = _decode_json_content(search_text) if search_text else []

        return {"query": query, "results": search_results}


def _parse_mcp_response(response_text: str) -> dict[str, Any]:
    """读取 MCP 的 JSON 响应或 SSE data 事件。"""
    stripped = response_text.strip()
    if stripped:
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            payload = None
        else:
            if isinstance(payload, dict):
                return payload

    for line in response_text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if not data or data == "[DONE]":
            continue
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and ("result" in payload or "error" in payload):
            return payload

    raise RuntimeError("网页搜索服务返回了无法解析的 JSON/SSE 响应")


def _extract_text(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    text_blocks = [
        item["text"]
        for item in content
        if isinstance(item, dict)
        and item.get("type") == "text"
        and isinstance(item.get("text"), str)
    ]
    return "\n\n".join(text_blocks).strip()


def _decode_json_content(content: str) -> Any:
    """Exa 有时把结构化结果序列化在 text block 中，尽量还原其 JSON。"""
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return content


def get_web_search_tools() -> list[Tool]:
    """返回网页搜索工具实例，供内置插件或其他工具提供者注册。"""
    return [WebSearchTool()]
