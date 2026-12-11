"""
dbmeta.agent_core.agent — ReAct 循环 (思考 → 调工具 → 看结果 → 再思考)

移植自本地 ai-agent-template/ai_agent/agent.py, 适配 dbmeta:
  - LLM 调用走 dbmeta.agent_core.router.LLMRouter (多 provider 自动降级);
  - 工具执行失败不中断 (结果以 JSON 交回模型自行纠错);
  - max_iterations 到达后强制总结;
  - 返回 trajectory (逐步留痕), 供会话持久化与调试。
"""

from __future__ import annotations

import json
from collections.abc import Callable

from dbmeta.agent_core.router import LLMRouter
from dbmeta.agent_core.tool_registry import ToolRegistry


class Agent:
    """单 agent 的 ReAct 循环。

    用法:
        agent = Agent(
            router=LLMRouter(),
            registry=registry,
            system_prompt="你是数据库助手…",
            enabled_tools=["list_databases", "run_sql"],
            max_iterations=6,
        )
        result = agent.run("哪个库容量最大?")
    """

    def __init__(
        self,
        router: LLMRouter | None = None,
        registry: ToolRegistry | None = None,
        system_prompt: str = "你是一个有帮助的助手。",
        enabled_tools: list[str] | None = None,
        max_iterations: int = 6,
        temperature: float | None = None,
        max_tokens: int = 4000,
        progress: Callable | None = None,
    ) -> None:
        if router is None:
            raise ValueError("需要 router")
        self.router = router
        self.registry = registry or ToolRegistry()
        self.system_prompt = system_prompt
        self.enabled_tools = enabled_tools
        self.max_iterations = max_iterations
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.progress = progress

    def run(self, user_query: str, history: list[dict] | None = None) -> dict:
        """执行 ReAct 循环。

        返回 {"result", "iterations", "trajectory", "tool_calls_count", "usage"}。
        """
        tools_schema = self.registry.get_schemas(self.enabled_tools)
        messages: list[dict] = [{"role": "system", "content": self.system_prompt}]
        for h in history or []:
            role = h.get("role")
            content = h.get("content")
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": user_query})

        trajectory: list[dict] = []
        tool_calls_count = 0
        usage_all = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        content = ""

        for i in range(self.max_iterations):
            content, tool_calls, usage = self.router.call(
                messages=messages,
                tools=tools_schema or None,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
            )
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                usage_all[k] = usage_all.get(k, 0) + (usage.get(k) or 0)
            trajectory.append(
                {
                    "iter": i + 1,
                    "role": "assistant",
                    "content": content,
                    "tool_calls": [
                        {"name": tc["name"], "arguments": tc["arguments"]} for tc in tool_calls
                    ],
                }
            )
            if self.progress:
                self.progress(f"  ▶ 第{i + 1}轮: {content[:120] or '(调用工具)'}")

            if not tool_calls:
                return {
                    "result": content,
                    "iterations": i + 1,
                    "trajectory": trajectory,
                    "tool_calls_count": tool_calls_count,
                    "usage": usage_all,
                }

            messages.append(
                {
                    "role": "assistant",
                    "content": content or "",
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                            },
                        }
                        for tc in tool_calls
                    ],
                }
            )

            for tc in tool_calls:
                result = self.registry.execute(tc["name"], tc["arguments"])
                tool_calls_count += 1
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
                trajectory.append(
                    {
                        "iter": i + 1,
                        "role": "tool",
                        "name": tc["name"],
                        "arguments": tc["arguments"],
                        "result_preview": result[:400],
                    }
                )
                if self.progress:
                    self.progress(f"    ✓ 工具 {tc['name']}: {result[:160]}")

        # 达到最大轮次: 强制总结
        messages.append(
            {
                "role": "user",
                "content": "已达最大迭代次数，请基于已有工具结果给出最终回答。",
            }
        )
        content, _tc, usage = self.router.call(
            messages=messages, tools=None, temperature=self.temperature
        )
        for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
            usage_all[k] = usage_all.get(k, 0) + (usage.get(k) or 0)
        trajectory.append({"iter": "final", "content": content})
        return {
            "result": content,
            "iterations": self.max_iterations,
            "trajectory": trajectory,
            "tool_calls_count": tool_calls_count,
            "usage": usage_all,
        }
