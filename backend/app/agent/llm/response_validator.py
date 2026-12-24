"""根据调用方提供的 JSON Schema 校验模型的 JSON 文本响应。"""

from __future__ import annotations

import json
from typing import Any, NoReturn

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for


def _reject_non_json_constant(value: str) -> NoReturn:
    """Python 默认允许 NaN / Infinity，但它们不是合法的 JSON 常量。"""
    raise ValueError(f"模型响应包含 JSON 不支持的常量：{value}")


class LLMResponseValidator:

    def validate(
        self,
        response_schema: dict[str, Any] | bool,
        model_response: str,
    ) -> Any:
        """校验通过后返回解析的数据，失败时保留异常类型和定位信息。"""
        # 1.判断校验规则是不是字典或布尔值
        if not isinstance(response_schema, (dict, bool)):
            raise SchemaError("response_schema 必须是字典或布尔值")
        # 2.设置默认校验类
        validator_class = Draft202012Validator
        if isinstance(response_schema, dict) and "$schema" in response_schema:
            dialect = response_schema["$schema"]
            if not isinstance(dialect, str):
                raise SchemaError("$schema 必须是 JSON Schema 版本 URI 字符串")
            # 会根据response_schema，选择相应的校验器类
            validator_class = validator_for(response_schema,default=None)
            if validator_class is None:
                raise SchemaError(f"不支持的 JSON Schema 版本：{dialect}")
        # 3.检查规则本身是否合法
        validator_class.check_schema(response_schema)

        if not isinstance(model_response, str):
            raise TypeError("model_response 必须是字符串")
        # 4.将数据转换为json
        data = json.loads(model_response, parse_constant=_reject_non_json_constant)
        # 5.创建验证器
        validator = validator_class(
            response_schema,
            format_checker=validator_class.FORMAT_CHECKER,
        )
        # 6.开始验证数据
        validator.validate(data)
        return data
