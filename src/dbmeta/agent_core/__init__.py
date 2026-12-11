"""
dbmeta.agent_core — 可插拔 agent 薄内核

三件套:
    ToolRegistry  工具注册表 (函数 → OpenAI function-calling schema)
    LLMRouter     多 provider 路由 (自动 fallback + 推理模型参数)
    Agent         ReAct 循环 (思考 → 调工具 → 看结果 → 再思考)

配套 dbmeta.agent_tools: 把只读数据库能力注册成工具集。
"""

from dbmeta.agent_core.agent import Agent
from dbmeta.agent_core.router import LLMRouter, is_reasoning_model
from dbmeta.agent_core.tool_registry import ToolRegistry

__all__ = ["Agent", "LLMRouter", "ToolRegistry", "is_reasoning_model"]
