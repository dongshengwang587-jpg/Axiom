from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

import pytest
from jsonschema.exceptions import SchemaError, ValidationError

from app.llm.response_validator import LLMResponseValidator


response_schema = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["ready", "retry", "blocked"],
        },
        "fix_tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "fix_task": {"type": "string"},
                    "fix_goal": {"type": "string"},
                },
                "required": ["fix_task", "fix_goal"],
                "additionalProperties": False,
            },
        },
        "reason": {
            "type": "string",
            "minLength": 1,
            "pattern": r"\S",
        },
    },

    # 注意：这两个配置与 properties 平级
    "required": ["status", "fix_tasks", "reason"],
    "additionalProperties": False,

    "if": {
        "required": ["status"],
        "properties": {
            "status": {"const": "ready"},
        },
    },
    "then": {
        "properties": {
            "fix_tasks": {"minItems": 1},
        },
    },
    "else": {
        "properties": {
            "fix_tasks": {"maxItems": 0},
        },
    },
}


@pytest.mark.parametrize("status", ["ready", "retry", "blocked"])
def test_valid_task_response(status: str) -> None:
    model_response = json.dumps(
        {
            "status": "retry",
            "fix_tasks": (
                []
            ),
            "reason": "",
        },
        ensure_ascii=False,
    )

    assert LLMResponseValidator().validate(response_schema, model_response) == json.loads(model_response)


@pytest.mark.parametrize("reason", [None, "", " \n\t", 1])
def test_invalid_reason(reason: Any) -> None:
    data = {"status": "retry", "fix_tasks": [], "reason": reason}
    with pytest.raises(ValidationError) as exc:
        LLMResponseValidator().validate(response_schema, json.dumps(data))
    assert list(exc.value.absolute_path) == ["reason"]


@pytest.mark.parametrize("status", ["ready", "retry", "blocked"])
def test_conditional_task_count(status: str) -> None:
    data = {
        "status": status,
        "fix_tasks": [] if status == "ready"
        else [{"fix_task": "安装依赖", "fix_goal": "成功导入"}],
        "reason": "测试条件约束",
    }
    with pytest.raises(ValidationError) as exc:
        LLMResponseValidator().validate(response_schema, json.dumps(data))
    assert list(exc.value.absolute_path) == ["fix_tasks"]


@pytest.mark.parametrize(
    "data",
    [
        {"status": "retry", "fix_tasks": []},
        {"status": "unknown", "fix_tasks": [], "reason": "原因"},
        {"status": "retry", "fix_tasks": "[]", "reason": "原因"},
        {"status": "retry", "fix_tasks": [], "reason": "原因", "extra": True},
        {"status": "ready", "fix_tasks": [{"fix_task": "安装依赖"}], "reason": "原因"},
        {
            "status": "ready",
            "fix_tasks": [{"fix_task": "安装依赖", "fix_goal": "导入", "extra": True}],
            "reason": "原因",
        },
    ],
)
def test_invalid_task_structure(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        LLMResponseValidator().validate(response_schema, json.dumps(data))


@pytest.mark.parametrize(
    ("schema", "data"),
    [
        ({"type": "array", "items": {"type": "integer"}, "uniqueItems": True}, [1, 2]),
        ({"type": "string", "minLength": 1}, "文本"),
        ({"type": "number", "minimum": 0}, 2.5),
        ({"type": "boolean"}, True),
        ({"type": "null"}, None),
        ({"oneOf": [{"type": "string"}, {"type": "integer"}]}, 7),
        ({"allOf": [{"type": "integer"}, {"minimum": 1}]}, 2),
        ({"anyOf": [{"const": "yes"}, {"const": "no"}]}, "yes"),
        ({"not": {"type": "number"}}, "text"),
        ({"$defs": {"count": {"type": "integer"}}, "$ref": "#/$defs/count"}, 3),
        ({}, ["arbitrary", {"nested": None}]),
        (True, None),
    ],
)
def test_unrelated_schemas(schema: dict[str, Any] | bool, data: Any) -> None:
    assert LLMResponseValidator().validate(schema, json.dumps(data)) == data


@pytest.mark.parametrize(
    ("schema", "data"),
    [
        ({"type": "integer"}, True),
        ({"type": "array", "items": {"type": "integer"}}, [1, "bad"]),
        ({"oneOf": [{"type": "number"}, {"type": "integer"}]}, 7),
        ({"type": "string", "format": "date-time"}, "not a timestamp"),
        ({"dependentRequired": {"credit_card": ["billing_address"]}}, {"credit_card": 123}),
        (False, {}),
    ],
)
def test_unrelated_schema_failures(schema: dict[str, Any] | bool, data: Any) -> None:
    with pytest.raises(ValidationError):
        LLMResponseValidator().validate(schema, json.dumps(data))


def test_nested_error_path() -> None:
    schema = {"type": "array", "items": {"type": "integer"}}
    with pytest.raises(ValidationError) as exc:
        LLMResponseValidator().validate(schema, '[1, "bad"]')
    assert exc.value.json_path == "$[1]"


@pytest.mark.parametrize("content", ["", " \n", "not JSON", "{} trailing", '```json\n{}\n```'])
def test_invalid_json(content: str) -> None:
    with pytest.raises(json.JSONDecodeError):
        LLMResponseValidator().validate({}, content)


@pytest.mark.parametrize("content", [None, {}, [], 1])
def test_response_must_be_text(content: Any) -> None:
    with pytest.raises(TypeError):
        LLMResponseValidator().validate({}, content)


@pytest.mark.parametrize("content", ["NaN", "Infinity", "-Infinity", '[1, NaN]'])
def test_non_json_constants(content: str) -> None:
    with pytest.raises(ValueError, match="JSON 不支持的常量"):
        LLMResponseValidator().validate({}, content)


@pytest.mark.parametrize(
    "schema",
    [
        {"properties": {"required": ["field"]}},
        {"type": "invalid-type"},
        {"$schema": "https://example.invalid/unsupported-draft"},
        {"$schema": []},
        [],
        None,
    ],
)
def test_invalid_schema_is_configuration_error(schema: Any) -> None:
    with pytest.raises(SchemaError):
        LLMResponseValidator().validate(schema, "{}")


def test_selects_declared_schema_version() -> None:
    schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "array",
        "items": [{"type": "integer"}, {"type": "string"}],
        "additionalItems": False,
    }
    validator = LLMResponseValidator()
    assert validator.validate(schema, '[1, "text"]') == [1, "text"]
    with pytest.raises(ValidationError):
        validator.validate(schema, '[1, "text", 3]')


def test_schema_is_not_modified() -> None:
    original = deepcopy(response_schema)
    LLMResponseValidator().validate(
        response_schema,
        '{"status": "retry", "fix_tasks": [], "reason": "temporary failure"}',
    )
    assert response_schema == original
