"""
dbmeta.plan_execute — Plan-Execute 编排策略

planner 拆任务 → executor 并行 → aggregator 汇总。
planner/aggregator 缺失或拆解失败时自动退化为 parallel (与 agent-base 行为一致)。
子任务按 assignee 分派给对应专家; 每个专家仍走 ReAct 工具型路径 (共享 registry 与 MCP 客户端)。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from dbmeta.orchestrator import (
    AgentResult,
    OrchestratorResult,
    _data_to_text,
    llm_call,
    run_expert,
    run_parallel,
)


def _parse_plan(plan_text: str) -> list[dict]:
    """从 planner 输出提取子任务 JSON (容忍 JSON / ```json``` 包裹 / 文本嵌入)。"""
    text = (plan_text or "").strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "subtasks" in data:
            return data["subtasks"]
        if isinstance(data, list):
            return data
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", text, re.DOTALL)
    if m:
        try:
            data = json.loads(m.group(1))
            if isinstance(data, dict) and "subtasks" in data:
                return data["subtasks"]
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass
    m = re.search(r'\{[^{}]*"subtasks"\s*:\s*\[.*?\]\s*\}', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0)).get("subtasks", [])
        except json.JSONDecodeError:
            pass
    return []


def run_plan_execute(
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
    """Plan-Execute 主入口。"""
    planner = experts.get("planner")
    if not planner:
        if progress:
            progress("planner 未配置, 退化为 parallel")
        return run_parallel(
            experts,
            subject,
            data,
            editor_profile,
            provider,
            progress,
            adapter=adapter,
            database=database,
            mcp_servers=mcp_servers,
        )

    registry = None
    mcp_clients: list = []
    if adapter is not None:
        from dbmeta.agent_tools import build_tool_registry, mount_mcp_tools

        registry = build_tool_registry(adapter, database)
        mcp_clients, _failed = mount_mcp_tools(registry, mcp_servers or [])

    executor_names = [n for n, p in experts.items() if p.get("role", "executor") == "executor"]
    data_text = _data_to_text(data)
    planner_user = (
        f"体检对象: {subject} (数据库类型: "
        f"{adapter.name if adapter is not None else 'unknown'})\n"
        f"可用专家 (assignee 只能用这些名字): {', '.join(executor_names)}\n\n"
        f"体检快照数据:\n{data_text[:20000]}\n\n"
        "请把本次体检拆解为 2-4 个子任务, 只输出 JSON 数组: "
        '[{"assignee": "专家名", "task": "任务描述", "expected_output": "期望产出"}]'
    )
    if progress:
        progress("[1/3] Planner 拆解子任务...")
    plan_content, _ = llm_call(
        system=planner["system_prompt"], user=planner_user, provider=provider, max_tokens=1500
    )
    subtasks = _parse_plan(plan_content)
    subtasks = [s for s in subtasks if isinstance(s, dict) and s.get("assignee") in executor_names]
    if not subtasks:
        if progress:
            progress("Planner 拆解失败, 退化为 parallel")
        for cl in mcp_clients:
            cl.close()
        return run_parallel(
            experts,
            subject,
            data,
            editor_profile,
            provider,
            progress,
            adapter=adapter,
            database=database,
            mcp_servers=mcp_servers,
        )
    if progress:
        for st in subtasks:
            progress(f"  - {st.get('assignee')}: {str(st.get('task'))[:60]}")

    # aggregator 优先, 无则用 editor
    summary_profile = experts.get("aggregator") or editor_profile

    t0 = time.time()
    executor_results: list[AgentResult] = []
    try:
        with ThreadPoolExecutor(max_workers=len(subtasks)) as ex:
            futures = {}
            for idx, st in enumerate(subtasks):
                assignee = st["assignee"]
                profile = experts[assignee]
                executor_query = (
                    f"原始体检对象: {subject}\n"
                    f"分配任务: {st.get('task', '?')}\n"
                    f"期望产出: {st.get('expected_output', '?')}\n"
                    "其它并行子任务 (无需关心, 结果会被汇总):\n"
                    + "\n".join(f"- {s.get('task', '?')}" for s in subtasks if s is not st)
                )
                futures[
                    ex.submit(
                        run_expert,
                        assignee,
                        profile,
                        executor_query,
                        provider,
                        progress,
                        adapter,
                        database,
                        registry,
                    )
                ] = idx
            for fut in as_completed(futures):
                executor_results.append(fut.result())
    finally:
        for cl in mcp_clients:
            cl.close()

    if progress:
        progress("[3/3] Aggregator 汇总...")
    executor_text = "\n\n".join(f"### {r.name} ({r.role})\n{r.result}" for r in executor_results)
    final, _ = llm_call(
        system=summary_profile["system_prompt"],
        user=(
            f"## 数据库 {subject} 体检\n原始快照:\n{data_text[:20000]}\n\n"
            f"## 子任务结论\n{executor_text}\n\n请综合输出最终体检报告。"
        ),
        provider=provider,
    )
    if not final.strip():
        final = executor_text
    return OrchestratorResult(
        strategy="plan_execute",
        experts=executor_results,
        final=final,
        total_elapsed=time.time() - t0,
    )
