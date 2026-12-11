"""
dbmeta.agent_core.router — 多 provider 路由 (自动 fallback)

与 ai-agent-template 的 LLMRouter 相比:
  - provider 解析复用 dbmeta.orchestrator.get_provider (含 Key 合法性校验 + 内置默认端点/模型
    + Web 设置页运行时配置), 不重复维护一份 provider 表;
  - 支持推理模型 (GLM-5.3 / MiniMax-M3 / deepseek-v4-pro 等): 自动用 temperature=0,
    并可透传 reasoning_effort 等额外参数;
  - fallback: 按优先级依次尝试, 单个 provider 失败(限流/余额不足/网络)自动降级。
"""

from __future__ import annotations

import os
from typing import Any

from dbmeta.orchestrator import get_provider

# 推理模型家族: 这些模型用 temperature=0 更稳, 且部分不接受 temperature>0
_REASONING_HINTS = ("glm-5", "glm-4.6", "glm-4.5", "minimax-m", "deepseek-v", "deepseek-r")

_THINK_RE = None  # 延迟编译


def _strip_think(text: str) -> str:
    """剥掉 <think>...</think> 思考块, 保留其后的正文 (MiniMax/GLM 常见输出格式)。"""
    global _THINK_RE
    import re

    if _THINK_RE is None:
        _THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
    return _THINK_RE.sub("", text or "").strip()


def _extract_content(msg: Any) -> str:
    """取模型输出正文: content 优先; 空且有 reasoning_content 时兜底 (推理模型常见)。"""
    content = (msg.content or "").strip()
    if not content:
        rc = (getattr(msg, "reasoning_content", None) or "").strip()
        if rc:
            content = rc
    content = _strip_think(content)
    # think 剥离后若为空, 说明全部内容都在 think 里 → 用原文 (有总比没有强)
    return content or (msg.content or "").strip()


def is_reasoning_model(model: str) -> bool:
    """粗判是否为推理模型家族 (大小写不敏感)。"""
    m = (model or "").lower()
    return any(h in m for h in _REASONING_HINTS)


class LLMRouter:
    """按优先级调用多个 provider, 失败自动降级。"""

    def __init__(
        self,
        priority: list[str] | None = None,
        env: dict | None = None,
        provider: str = "auto",
        extra_body: dict | None = None,
        fallback: bool = True,
    ) -> None:
        """
        priority: 降级顺序的 provider 名 (如 ["deepseek","zhipu","minimax","ollama"]);
                   为空时按 provider 环境变量 + 内置顺序;
        provider: "auto" 表示按 priority 自动选; 指定名则优先用它;
        fallback: 指定 provider 失败后是否继续按 priority 降级 (默认 True,
                   余额不足/限流/网络抖动不再导致整体失败);
        extra_body: 透传给服务商的额外参数 (如 {"reasoning_effort": "high"})。
        """
        self.priority = priority or self._default_priority(env)
        self.env = env or os.environ
        self.provider = provider
        self.extra_body = extra_body or {}
        self.fallback = fallback

    @staticmethod
    def _default_priority(env: dict | None = None) -> list[str]:
        """默认降级顺序: 运行时配置的 provider 优先, 其余按已配置 key 的顺序。"""
        env = env or os.environ
        order = ["deepseek", "zhipu", "minimax", "openai", "ollama"]
        configured = (env.get("LLM_PROVIDER") or "").strip().lower()
        if configured and configured in order:
            order.remove(configured)
            order.insert(0, configured)
        return order

    def _resolve(self, name: str) -> tuple[str, str, str]:
        """取 (base_url, api_key, model)。"""
        return get_provider(name)

    def call(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str = "auto",
        temperature: float | None = None,
        max_tokens: int = 4000,
    ) -> tuple[str, list[dict], dict]:
        """调用 LLM; 返回 (content, tool_calls, usage)。失败会逐个 provider 降级。"""
        from openai import OpenAI

        if self.provider and self.provider != "auto":
            targets = [self.provider]
            if self.fallback:
                targets += [p for p in self.priority if p != self.provider]
        else:
            targets = self.priority
        last_err: Exception | None = None
        for name in targets:
            try:
                base_url, api_key, model = self._resolve(name)
            except Exception as e:
                last_err = e
                continue
            try:
                client = OpenAI(base_url=base_url, api_key=api_key, timeout=120)
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                }
                temp = temperature
                if temp is None:
                    temp = 0.0 if is_reasoning_model(model) else 0.3
                if temp > 0:
                    kwargs["temperature"] = temp
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = tool_choice
                if self.extra_body:
                    kwargs["extra_body"] = self.extra_body
                resp = client.chat.completions.create(**kwargs)
                msg = resp.choices[0].message
                content = _extract_content(msg)
                tool_calls = []
                for tc in msg.tool_calls or []:
                    import json

                    try:
                        args = json.loads(tc.function.arguments or "{}")
                    except ValueError:
                        args = {}
                    tool_calls.append({"id": tc.id, "name": tc.function.name, "arguments": args})
                usage = {
                    "prompt_tokens": getattr(resp.usage, "prompt_tokens", 0) or 0,
                    "completion_tokens": getattr(resp.usage, "completion_tokens", 0) or 0,
                    "total_tokens": getattr(resp.usage, "total_tokens", 0) or 0,
                    "model": model,
                    "provider": name,
                    "base_url": base_url,
                }
                return content, tool_calls, usage
            except Exception as e:
                last_err = e
                continue
        raise RuntimeError(
            f"所有 LLM provider 均失败: {last_err}。"
            "提示: 若为 Connection error 请检查本机网络/代理; 402 为余额不足; 429 为限流。"
        )
