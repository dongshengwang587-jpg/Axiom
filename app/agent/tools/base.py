from __future__ import annotations

import inspect
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from app.agent.context import RunContext
from app.agent.tools.context import ToolContext

@dataclass
class ToolResult:
    """工具执行结果。output 是给 LLM 的结构化响应，duration_ms 是耗时。"""

    output: dict[str, Any]
    duration_ms: int = 0


class Tool(ABC):
    """工具抽象基类。子类定义 name / description / parameters 并实现 execute。"""

    name: str
    description: str
    parameters: dict[str, Any]
    metadata:dict[str, Any]
    permission: str = "read_only"  # read_only / control
    inject_conversation_id: bool = True
    _TYPE_MAP = {
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "array": list,
        "object": dict,
    }

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if cls is Tool or inspect.isabstract(cls) or cls.__dict__.get("_skip_tool_validation"):
            return

        missing_fields = [
            field
            for field in ("name", "description", "parameters")
            if getattr(cls, field, None) is None
        ]
        if missing_fields:
            fields_text = ", ".join(missing_fields)
            raise TypeError(f"{cls.__name__} 必须定义字段：{fields_text}")

        empty_fields: list[str] = []
        name = getattr(cls, "name")
        if not isinstance(name, property) and not str(name).strip():
            empty_fields.append("name")
        description = getattr(cls, "description")
        if not isinstance(description, property) and not str(description).strip():
            empty_fields.append("description")
        parameters = getattr(cls, "parameters")
        if not isinstance(parameters, property) and not parameters:
            empty_fields.append("parameters")
        if empty_fields:
            fields_text = ", ".join(empty_fields)
            raise TypeError(f"{cls.__name__} 字段不能为空：{fields_text}")

    @abstractmethod
    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any):
        """执行工具，返回结构化数据。异常由 ToolRegistry 统一捕获包装。"""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        schema = self.parameters or {}
        if schema.get("type", "object") != "object":
            raise ValueError(
                f"Schema 顶层类型必须为 object，当前为 {schema.get('type')!r}"
            )
        return self._validate(params, {**schema, "type": "object"}, "")

    def _validate(self, val: Any, schema: dict[str, Any], path: str) -> list[str]:
        label = path or "参数"
        t = schema.get("type")
        types = t if isinstance(t, list) else [t]

        if not self._matches_type(val, types):
            return [f"{label} 应为 {' 或 '.join(types)} 类型"]

        errors = []

        if "enum" in schema and val not in schema["enum"]:
            errors.append(f"{label} 须为以下值之一：{schema['enum']}")

        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if "minimum" in schema and val < schema["minimum"]:
                errors.append(f"{label} 须 >= {schema['minimum']}")
            if "maximum" in schema and val > schema["maximum"]:
                errors.append(f"{label} 须 <= {schema['maximum']}")

        if isinstance(val, str):
            if "minLength" in schema and len(val) < schema["minLength"]:
                errors.append(f"{label} 最短 {schema['minLength']} 个字符")
            if "maxLength" in schema and len(val) > schema["maxLength"]:
                errors.append(f"{label} 最长 {schema['maxLength']} 个字符")

        if isinstance(val, dict):
            props = schema.get("properties", {})
            for k in schema.get("required", []):
                if k not in val:
                    errors.append(f"缺少必填字段：{path + '.' + k if path else k}")
            for k, v in val.items():
                if k in props:
                    errors.extend(
                        self._validate(v, props[k], f"{path}.{k}" if path else k)
                    )

        if isinstance(val, list) and "items" in schema:
            for i, item in enumerate(val):
                errors.extend(
                    self._validate(
                        item, schema["items"], f"{path}[{i}]" if path else f"[{i}]"
                    )
                )

        return errors

    def _matches_type(self, val: Any, types: list[str]) -> bool:
        for t in types:
            if t == "null" and val is None:
                return True
            if t in ("integer", "number") and isinstance(val, bool):
                continue
            expected = self._TYPE_MAP.get(t)
            if expected is not None and isinstance(val, expected):
                return True
        return False

    def to_schema(self) -> dict[str, Any]:
        """返回工具原始 schema，由 Provider.format_tools() 适配为目标协议格式。"""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }

    def approval_summary(self, arguments: dict[str, Any]) -> str:
        """展示代码声明的操作说明；具体参数另行完整展示，不让模型编造审批内容。"""
        return self.description.strip()

    def execution_error(self, data: Any) -> str | None:
        """显式失败信号；查询结果中的业务 status 不代表查询工具执行失败。"""
        if isinstance(data, dict) and data.get("success") is False:
            return str(data.get("error") or "工具返回失败")
        return None


class ApprovalRequiredTool(Tool):
    """只能由 ToolRegistry 转换为待审批申请的控制工具。"""

    _skip_tool_validation = True
    permission = "control"

    def execute(self, ctx: ToolContext, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("控制工具不能直接执行，必须通过 ToolRegistry 创建审批申请")
