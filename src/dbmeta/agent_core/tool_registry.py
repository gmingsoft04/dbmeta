"""
dbmeta.agent_core.tool_registry — 工具注册表 (LLM function-calling 薄内核)

移植自本地 ai-agent-template/ai_agent/tool_registry.py, 去掉第三方依赖, 只用标准库。
用法:
    registry = ToolRegistry()

    @registry.tool(description="列出业务库")
    def list_databases(db_type: str = "mysql") -> dict:
        ...

    schemas = registry.get_schemas(["list_databases"])   # OpenAI tools 参数
    raw = registry.execute("list_databases", {"db_type": "mysql"})  # JSON 字符串
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from typing import Any

_TYPE_MAP = {
    int: "integer",
    float: "number",
    bool: "boolean",
    str: "string",
    list: "array",
    dict: "object",
}


def _docstring_params(doc: str) -> dict[str, str]:
    """从 Google/NumPy 风格 docstring 抽取参数说明。"""
    import re

    out: dict[str, str] = {}
    try:
        for m in re.finditer(r"(\w+)\s*\([^)]*\)\s*:\s*([^\n]+)", doc or ""):
            out[m.group(1)] = m.group(2).strip()
    except Exception:
        pass
    return out


def _build_parameters(func: Callable) -> dict:
    """从函数签名自动生成 JSON Schema (类型/默认值/必填/文档说明)。"""
    sig = inspect.signature(func)
    descriptions = _docstring_params(inspect.getdoc(func) or "")
    properties: dict[str, Any] = {}
    required: list[str] = []
    for name, param in sig.parameters.items():
        if name in ("self", "cls") or param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        json_type = "string"
        ann = param.annotation
        if ann is not inspect.Parameter.empty:
            for py_type, name_json in _TYPE_MAP.items():
                if ann is py_type:
                    json_type = name_json
                    break
        prop: dict[str, Any] = {"type": json_type}
        if name in descriptions:
            prop["description"] = descriptions[name]
        if param.default is inspect.Parameter.empty:
            required.append(name)
        else:
            prop["default"] = param.default
        properties[name] = prop
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


class ToolRegistry:
    """注册并执行可供 LLM 调用的工具。"""

    def __init__(self) -> None:
        self._funcs: dict[str, Callable] = {}
        self._schemas: list[dict] = []

    def register(self, name: str, description: str, parameters: dict, func: Callable) -> None:
        """注册单个工具。"""
        self._funcs[name] = func
        self._schemas.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters,
                },
            }
        )

    def tool(
        self,
        description: str = "",
        name: str | None = None,
        parameters: dict | None = None,
    ) -> Callable:
        """装饰器: 把函数注册为工具。"""

        def decorator(func: Callable) -> Callable:
            tool_name = name or func.__name__
            params = parameters or _build_parameters(func)
            desc = description or (func.__doc__ or "").strip().split("\n")[0]
            self.register(tool_name, desc, params, func)
            return func

        return decorator

    def register_batch(self, tools: list[dict]) -> None:
        """批量注册: [{"name","description","parameters","func"}]。"""
        for t in tools:
            self.register(
                name=t["name"],
                description=t["description"],
                parameters=t["parameters"],
                func=t["func"],
            )

    def get_schemas(self, enabled: list[str] | None = None) -> list[dict]:
        """取 OpenAI function-calling 的 tools 参数。"""
        if enabled is None:
            return list(self._schemas)
        allow = set(enabled)
        return [s for s in self._schemas if s["function"]["name"] in allow]

    def _coerce_types(self, arguments: dict, schema: dict) -> dict:
        """按 schema 转换参数类型 (LLM 常把数字/布尔当字符串传)。"""
        props = schema.get("properties", {})
        coerced: dict[str, Any] = {}
        for key, value in arguments.items():
            prop_type = props.get(key, {}).get("type", "string")
            try:
                if prop_type == "integer" and isinstance(value, str):
                    coerced[key] = int(value)
                elif prop_type == "number" and isinstance(value, str):
                    coerced[key] = float(value)
                elif prop_type == "boolean" and isinstance(value, str):
                    coerced[key] = value.lower() in ("true", "1", "yes")
                else:
                    coerced[key] = value
            except (TypeError, ValueError):
                coerced[key] = value
        return coerced

    def execute(self, name: str, arguments: dict | None = None) -> str:
        """执行工具, 返回 JSON 字符串 (异常也包装成 JSON, 不向上抛)。"""
        arguments = arguments or {}
        if name not in self._funcs:
            return json.dumps({"error": f"工具 '{name}' 未注册"}, ensure_ascii=False)
        schema = next(
            (s["function"] for s in self._schemas if s["function"]["name"] == name),
            None,
        )
        if schema and schema.get("parameters"):
            arguments = self._coerce_types(arguments, schema["parameters"])
        try:
            result = self._funcs[name](**arguments)
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as e:
            return json.dumps({"error": f"工具 '{name}' 执行失败: {e}"}, ensure_ascii=False)

    def list_tools(self) -> list[str]:
        return list(self._funcs.keys())
