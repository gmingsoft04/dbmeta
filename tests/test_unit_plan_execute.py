"""单元测试: plan_execute 编排策略 — mock llm_call, 无网络。"""

import pytest

from dbmeta import orchestrator
from dbmeta.plan_execute import _parse_plan, run_plan_execute

pytestmark = pytest.mark.unit


class _FakeAdapter:
    name = "mysql"


def _experts():
    return {
        "capacity_expert": {"name": "容量", "role": "executor", "system_prompt": "c"},
        "freshness_expert": {"name": "新鲜度", "role": "executor", "system_prompt": "f"},
        "planner": {"name": "规划", "role": "planner", "system_prompt": "p"},
        "aggregator": {"name": "汇总", "role": "aggregator", "system_prompt": "a"},
    }


def _install(monkeypatch, plan_text, expert_results=None, calls=None):
    """mock llm_call: 第1次 = planner 输出, 之后 = executor/aggregator 输出。"""
    outputs = [plan_text] + list(expert_results or [])
    state = {"i": 0}

    def fake_llm(system=None, user=None, provider="auto", max_tokens=4000, temperature=0.3):
        idx = state["i"]
        state["i"] += 1
        if calls is not None:
            calls.append({"system": system, "user": user})
        return outputs[idx] if idx < len(outputs) else "ok", {"total_tokens": 1}

    monkeypatch.setattr("dbmeta.plan_execute.llm_call", fake_llm)


def test_parse_plan_json_array():
    assert _parse_plan('[{"assignee": "a", "task": "t"}]') == [{"assignee": "a", "task": "t"}]


def test_parse_plan_subtasks_key():
    out = _parse_plan('{"subtasks": [{"assignee": "a", "task": "t", "expected_output": "e"}]}')
    assert out[0]["assignee"] == "a"


def test_parse_plan_code_fence():
    out = _parse_plan('前言\n```json\n[{"assignee": "a", "task": "t"}]\n```\n后记')
    assert out[0]["task"] == "t"


def test_parse_plan_garbage_returns_empty():
    assert _parse_plan("完全不是 JSON") == []


def test_plan_execute_full_flow(monkeypatch):
    calls = []
    _install(
        monkeypatch,
        plan_text=(
            '[{"assignee": "capacity_expert", "task": "容量分析", "expected_output": "容量结论"}]'
        ),
        expert_results=["容量子结论"],
        calls=calls,
    )
    # executor 走 run_expert → orchestrator.llm_call (一次性路径, adapter=None)
    monkeypatch.setattr(
        orchestrator,
        "llm_call",
        lambda **kw: (
            "容量子结论",
            {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        ),
    )
    res = run_plan_execute(_experts(), "mydb", {}, {"system_prompt": "汇总"}, adapter=None)
    assert res.strategy == "plan_execute"
    assert "容量子结论" in res.final
    assert res.experts[0].name == "capacity_expert"
    # aggregator 收到了子任务结论
    assert any("容量子结论" in (c["user"] or "") for c in calls)


def test_plan_execute_no_planner_falls_back(monkeypatch):
    experts = {k: v for k, v in _experts().items() if k != "planner"}
    seen = {}

    def _fake_parallel(experts, subject, data, editor, provider, progress, **kw):
        seen["called"] = True
        seen["mcp"] = kw.get("mcp_servers")
        return orchestrator.OrchestratorResult(strategy="parallel", final="parallel-ok")

    monkeypatch.setattr("dbmeta.plan_execute.run_parallel", _fake_parallel)
    res = run_plan_execute(experts, "mydb", {}, {"system_prompt": "e"}, mcp_servers=["x"])
    assert res.final == "parallel-ok"
    assert seen["mcp"] == ["x"]


def test_plan_execute_bad_plan_falls_back(monkeypatch):
    experts = _experts()
    experts.pop("aggregator")  # 无 aggregator, 用 editor 汇总
    _install(monkeypatch, plan_text="乱七八糟")  # 解析失败
    seen = {}

    def _fake_parallel(experts, subject, data, editor, provider, progress, **kw):
        seen["called"] = True
        return orchestrator.OrchestratorResult(strategy="parallel", final="fb")

    monkeypatch.setattr("dbmeta.plan_execute.run_parallel", _fake_parallel)
    res = run_plan_execute(experts, "mydb", {}, {"system_prompt": "e"})
    assert seen["called"] is True
    assert res.final == "fb"


def test_plan_execute_skips_unknown_assignee(monkeypatch):
    calls = []
    _install(
        monkeypatch,
        plan_text=(
            '[{"assignee": "ghost_expert", "task": "不存在"},'
            '{"assignee": "capacity_expert", "task": "容量"}]'
        ),
        expert_results=["容量子结论"],
        calls=calls,
    )
    monkeypatch.setattr(
        orchestrator,
        "llm_call",
        lambda **kw: (
            "容量子结论",
            {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        ),
    )
    res = run_plan_execute(_experts(), "mydb", {}, {"system_prompt": "汇总"}, adapter=None)
    # ghost 被过滤, 只剩 capacity 一个子任务
    assert len(res.experts) == 1
    assert res.experts[0].name == "capacity_expert"
