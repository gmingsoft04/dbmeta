"""
dbmeta.orchestrator — 精简多 Agent 编排器（不依赖外部框架）

只保留 2 种策略：
  - parallel：3 专家并行 → 主编汇总
  - sequential：3 专家串行 → 主编汇总

为何不实现 plan_execute：单库体检任务维度清晰（容量/新鲜度/结构），
硬拆给 planner 反而让小模型任务更不稳定。parallel 够用。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from openai import OpenAI


@dataclass
class AgentResult:
    name: str
    role: str
    system_prompt: str
    result: str
    elapsed: float
    tool_calls_count: int = 0
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass
class OrchestratorResult:
    strategy: str
    experts: list[AgentResult] = field(default_factory=list)
    final: str = ""
    total_elapsed: float = 0.0


# === LLM 路由 ===


_DEFAULT_BASE_URL = {
    "zhipu": "https://open.bigmodel.cn/api/coding/paas/v4",
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "minimax": "https://api.minimaxi.com/v1",
    "ollama": "http://localhost:11434/v1",
}
_DEFAULT_MODEL = {
    "zhipu": "glm-5.3-flash",
    "openai": "gpt-4o-mini",
    "deepseek": "deepseek-chat",
    "minimax": "MiniMax-M2",
    "ollama": "qwen3:0.6b",
}


def get_provider(name: str = "auto") -> tuple[str, str, str]:
    """根据 name 返回 (base_url, api_key, model)。name=auto 时按可用 key 自动选。

    显式点名 provider 时，base_url/model 缺省用内置默认值（Web 设置页只让填 API Key）；
    auto 模式不放宽：云端 provider 必须有 key，ollama 必须显式给 OLLAMA_BASE_URL，
    否则会在无 ollama 的机器上被静默选中。
    """
    explicit = name != "auto"
    candidates = [
        ("zhipu", "ZHIPU_BASE_URL", "ZHIPU_API_KEY", "ZHIPU_MODEL"),
        ("openai", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL"),
        ("deepseek", "DEEPSEEK_BASE_URL", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL"),
        ("minimax", "MINIMAX_BASE_URL", "MINIMAX_API_KEY", "MINIMAX_MODEL"),
        ("ollama", "OLLAMA_BASE_URL", "OLLAMA_API_KEY", "OLLAMA_MODEL"),
    ]
    if explicit:
        candidates = [c for c in candidates if c[0] == name] + [
            c for c in candidates if c[0] != name
        ]

    for _name, url_k, key_k, model_k in candidates:
        url = os.environ.get(url_k, "").rstrip("/")
        key = os.environ.get(key_k, "").strip()
        model = os.environ.get(model_k, "").strip()
        if explicit:
            url = url or _DEFAULT_BASE_URL.get(_name, "")
            model = model or _DEFAULT_MODEL.get(_name, "")
        if not url:
            continue
        if not key and _name != "ollama":
            continue
        if not model:
            continue
        # API Key 会进 Authorization 请求头 (仅允许 ASCII 可打印字符)。
        # 曾有人把「密钥：xxx」整段粘进 Key → 中文冒号 → httpx 编码崩。
        for ch in key:
            if ord(ch) < 32 or ord(ch) > 126:
                raise RuntimeError(
                    f"{_name} 的 API Key 含非法字符（如中文/全角符号），请到设置页重新粘贴纯 Key"
                )
        return (url, key or "ollama", model)

    raise RuntimeError(
        "没有可用的 LLM provider：请设置环境变量 ZHIPU_API_KEY / OPENAI_API_KEY / "
        "DEEPSEEK_API_KEY / OLLAMA_BASE_URL（含 *_BASE_URL 与 *_MODEL），"
        "或在 Web 设置页填写后保存（写入运行时配置并立即生效）"
    )


def llm_call(
    system: str, user: str, provider: str = "auto", max_tokens: int = 4000, temperature: float = 0.3
) -> tuple[str, dict]:
    """统一 LLM 调用入口。返回 (content, usage_dict)。"""
    base_url, api_key, model = get_provider(provider)
    client = OpenAI(base_url=base_url, api_key=api_key)
    t0 = time.time()
    resp = client.chat.completions.create(
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    elapsed = time.time() - t0
    # 推理模型适配: content 为空时回退 reasoning_content, 并剥离 <think> 思考块
    # (glm-5.3-flash 实测: content 为空, 答案在 reasoning_content 或 think 之后)
    from dbmeta.agent_core.router import _extract_content

    content = _extract_content(resp.choices[0].message)
    usage = {
        "prompt_tokens": getattr(resp.usage, "prompt_tokens", 0) or 0,
        "completion_tokens": getattr(resp.usage, "completion_tokens", 0) or 0,
        "total_tokens": getattr(resp.usage, "total_tokens", 0) or 0,
        "duration_ms": int(elapsed * 1000),
        "model": model,
        "provider": base_url,
    }
    return content, usage


# === 专家执行（无 tools 声明 → 单次 LLM；有 tools 声明 → ReAct 工具型 agent）===


def _tools_agent(
    profile: dict,
    provider: str,
    adapter,
    database: str | None,
    registry=None,
    extra_tools: list[str] | None = None,
):
    """为声明了 tools 的专家构建工具型 agent (延迟导入避免循环依赖)。

    registry 为 None 时自建 (仅 DB 工具); 传入共享 registry 时复用
    (并行专家共享同一套工具与 MCP 客户端, 避免重复启动子进程)。
    """
    from dbmeta.agent_core import Agent, LLMRouter
    from dbmeta.agent_tools import build_tool_registry

    if registry is None:
        registry = build_tool_registry(adapter, database)
    enabled = list(profile["tools"]) + list(extra_tools or [])
    return Agent(
        router=LLMRouter(provider=provider),
        registry=registry,
        system_prompt=profile["system_prompt"],
        enabled_tools=enabled,
        max_iterations=5,
    )


def run_expert(
    name: str,
    profile: dict,
    task_prompt: str,
    provider: str = "auto",
    progress: Callable | None = None,
    adapter=None,
    database: str | None = None,
    registry=None,
    extra_tools: list[str] | None = None,
) -> AgentResult:
    """单个专家独立执行。profile = {name, role, system_prompt, tools?}

    声明 tools 且提供了 adapter 时走 ReAct 工具型 agent (模型可自主取数深挖);
    否则退回一次性 LLM 调用 (行为与旧版一致)。
    """
    if progress:
        progress(f"  ▶ {profile.get('name', name)} 开始…")
    t0 = time.time()
    tools = profile.get("tools") or []
    try:
        if tools and adapter is not None:
            agent = _tools_agent(profile, provider, adapter, database, registry, extra_tools)
            result = agent.run(task_prompt)
            elapsed = time.time() - t0
            usage = result.get("usage", {})
            if progress:
                progress(
                    f"  ✓ {profile.get('name', name)} 完成 "
                    f"({elapsed:.1f}s, 工具×{result.get('tool_calls_count', 0)}, "
                    f"{usage.get('total_tokens', 0)} tokens)"
                )
            return AgentResult(
                name=name,
                role=profile.get("role", "executor"),
                system_prompt=profile["system_prompt"],
                result=result["result"],
                elapsed=elapsed,
                tool_calls_count=result.get("tool_calls_count", 0),
                tokens_in=usage.get("prompt_tokens", 0),
                tokens_out=usage.get("completion_tokens", 0),
            )

        content, usage = llm_call(
            system=profile["system_prompt"], user=task_prompt, provider=provider
        )
        elapsed = time.time() - t0
        if progress:
            progress(
                f"  ✓ {profile.get('name', name)} 完成 ({elapsed:.1f}s, {usage['total_tokens']} tokens)"
            )
        return AgentResult(
            name=name,
            role=profile.get("role", "executor"),
            system_prompt=profile["system_prompt"],
            result=content,
            elapsed=elapsed,
            tokens_in=usage["prompt_tokens"],
            tokens_out=usage["completion_tokens"],
        )
    except Exception as e:
        elapsed = time.time() - t0
        if progress:
            progress(f"  ✗ {profile.get('name', name)} 失败: {e}", error=True)
        return AgentResult(
            name=name,
            role=profile.get("role", "executor"),
            system_prompt=profile["system_prompt"],
            result=f"[错误] {e}",
            elapsed=elapsed,
        )


# === 编排策略 ===


def _data_to_text(data: dict) -> str:
    """把 tools 输出的 dict 压成 LLM 友好的纯文本（避免 JSON 嵌套过深）"""
    import json

    return json.dumps(data, ensure_ascii=False, default=str, indent=2)[:100_000]


def run_parallel(
    experts: dict,
    subject: str,
    data: dict,
    editor_profile: dict,
    provider: str = "auto",
    progress: Callable | None = None,
    adapter=None,
    database: str | None = None,
    mcp_servers: list[dict] | None = None,
) -> OrchestratorResult:
    """并行：所有 executor 专家同时跑，editor 最后汇总。"""
    executors = {n: p for n, p in experts.items() if p.get("role", "executor") == "executor"}
    if not executors:
        return OrchestratorResult(strategy="parallel", final="[错误] 无可用 executor")
    if progress:
        progress(f"并行启动 {len(executors)} 个专家...")

    # 共享工具集: 各专家共用一份 registry + 同一批 MCP 客户端 (不重复起子进程)
    registry = None
    mcp_clients: list = []
    extra_tools: list[str] = []
    if adapter is not None:
        from dbmeta.agent_tools import build_tool_registry, mount_mcp_tools

        registry = build_tool_registry(adapter, database)
        mcp_clients, failed = mount_mcp_tools(registry, mcp_servers or [])
        extra_tools = [n for n in registry.list_tools() if n.startswith("mcp_")]
        if failed and progress:
            progress(f"  ⚠ MCP 服务挂载失败: {', '.join(failed)}", error=True)

    data_text = _data_to_text(data)
    user_prompt = f"## 数据库体检数据\n{data_text}\n\n请基于以上真实数据，从你的专业角度分析。"

    t0 = time.time()
    try:
        with ThreadPoolExecutor(max_workers=len(executors)) as ex:
            futures = {
                ex.submit(
                    run_expert,
                    n,
                    p,
                    user_prompt,
                    provider,
                    progress,
                    adapter,
                    database,
                    registry,
                    extra_tools,
                ): n
                for n, p in executors.items()
            }
            results = [f.result() for f in as_completed(futures)]
    finally:
        for cl in mcp_clients:
            cl.close()
    # 按定义顺序排
    name_to_result = {r.name: r for r in results}
    ordered = [name_to_result[n] for n in executors if n in name_to_result]

    # 主编汇总
    if progress:
        progress("主编汇总...")
    expert_text = "\n\n".join(f"### {r.name}（{r.role}）\n{r.result}" for r in ordered)
    final, final_usage = llm_call(
        system=editor_profile["system_prompt"],
        user=f"## 数据库 {subject} 体检原始数据\n{data_text}\n\n## 各专家结论\n{expert_text}\n\n请综合输出最终体检报告。",
        provider=provider,
    )
    if progress:
        progress(f"✓ 主编完成 ({final_usage['duration_ms'] / 1000:.1f}s)")

    # 兜底：主编输出空时直接拼接专家结论
    if not final.strip():
        final = expert_text

    total = time.time() - t0
    return OrchestratorResult(
        strategy="parallel", experts=ordered, final=final, total_elapsed=total
    )


def run_sequential(
    experts: dict,
    subject: str,
    data: dict,
    editor_profile: dict,
    provider: str = "auto",
    progress: Callable | None = None,
    adapter=None,
    database: str | None = None,
    mcp_servers: list[dict] | None = None,
) -> OrchestratorResult:
    """串行：每个 executor 看到前一个的输出，editor 最后汇总。"""
    executors = list(n for n, p in experts.items() if p.get("role", "executor") == "executor")
    if not executors:
        return OrchestratorResult(strategy="sequential", final="[错误] 无可用 executor")

    registry = None
    mcp_clients: list = []
    extra_tools: list[str] = []
    if adapter is not None:
        from dbmeta.agent_tools import build_tool_registry, mount_mcp_tools

        registry = build_tool_registry(adapter, database)
        mcp_clients, failed = mount_mcp_tools(registry, mcp_servers or [])
        extra_tools = [n for n in registry.list_tools() if n.startswith("mcp_")]
        if failed and progress:
            progress(f"  ⚠ MCP 服务挂载失败: {', '.join(failed)}", error=True)

    data_text = _data_to_text(data)
    history: list[str] = []
    results: list[AgentResult] = []
    t0 = time.time()

    try:
        for name in executors:
            profile = experts[name]
            prev = "\n\n".join(history) if history else ""
            user = f"## 体检数据\n{data_text}\n\n"
            if prev:
                user += f"## 前序专家结论\n{prev}\n\n请从你的专业角度补充差异化分析。\n\n"
            user += "请输出你的专业分析。"
            if progress:
                progress(f"  → {profile['name']} 开始...")
            r = run_expert(
                name, profile, user, provider, progress, adapter, database, registry, extra_tools
            )
            results.append(r)
            history.append(f"### {profile['name']}\n{r.result}")
    finally:
        for cl in mcp_clients:
            cl.close()

    if progress:
        progress("主编汇总...")
    expert_text = "\n\n".join(history)
    final, _ = llm_call(
        system=editor_profile["system_prompt"],
        user=f"## 体检数据\n{data_text}\n\n## 各专家结论\n{expert_text}\n\n请综合输出最终报告。",
        provider=provider,
    )

    if not final.strip():
        final = expert_text
    total = time.time() - t0
    return OrchestratorResult(
        strategy="sequential", experts=results, final=final, total_elapsed=total
    )
