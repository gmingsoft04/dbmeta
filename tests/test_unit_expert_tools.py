"""单元测试: 体检专家的工具化 (experts.yaml tools: 字段) — mock agent/LLM, 无网络。"""

import pytest

from dbmeta import orchestrator
from dbmeta.orchestrator import AgentResult, run_expert

pytestmark = pytest.mark.unit


class _FakeAgent:
    """替代 _tools_agent 返回的 Agent, 记录入参并返回固定结果。"""

    last_init = None
    last_task = None

    def __init__(self, router=None, registry=None, system_prompt="", enabled_tools=None, **kw):
        type(self).last_init = {
            "system_prompt": system_prompt,
            "enabled_tools": enabled_tools,
        }

    def run(self, task_prompt):
        type(self).last_task = task_prompt
        return {
            "result": "工具化结论",
            "tool_calls_count": 3,
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        }


class _FakeAdapter:
    name = "mysql"


@pytest.fixture()
def fake_agent(monkeypatch):
    _FakeAgent.last_init = None
    _FakeAgent.last_task = None

    def _factory(profile, provider, adapter, database, registry=None, extra_tools=None):
        return _FakeAgent(
            router=None,
            registry=None,
            system_prompt=profile["system_prompt"],
            enabled_tools=profile["tools"],
        )

    monkeypatch.setattr(orchestrator, "_tools_agent", _factory)
    return _FakeAgent


# ===== 有 tools 声明 → ReAct 工具路径 =====


def test_expert_with_tools_uses_agent(fake_agent):
    profile = {
        "name": "容量专家",
        "role": "executor",
        "system_prompt": "容量分析…",
        "tools": ["list_databases", "run_sql"],
    }
    adapter = _FakeAdapter()
    r = run_expert(
        "capacity", profile, "体检数据…", provider="deepseek", adapter=adapter, database="mydb"
    )
    assert isinstance(r, AgentResult)
    assert r.result == "工具化结论"
    assert r.tool_calls_count == 3
    assert r.tokens_in == 100 and r.tokens_out == 50
    # agent 收到了专家的 system_prompt 与授权的工具清单
    assert fake_agent.last_init["system_prompt"] == "容量分析…"
    assert fake_agent.last_init["enabled_tools"] == ["list_databases", "run_sql"]
    # agent 收到的任务 = 体检数据 prompt
    assert "体检数据" in fake_agent.last_task


def test_expert_tools_without_adapter_falls_back(monkeypatch):
    """声明了 tools 但没给 adapter (如 CLI 未配 DB) → 退回一次性 LLM, 不炸。"""
    called = {"agent": False}

    def _no_agent(*a, **k):
        called["agent"] = True
        raise AssertionError("不应构建 agent")

    monkeypatch.setattr(orchestrator, "_tools_agent", _no_agent)
    monkeypatch.setattr(
        orchestrator,
        "llm_call",
        lambda **kw: (
            "一次性结论",
            {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        ),
    )
    profile = {"name": "容量专家", "system_prompt": "s", "tools": ["run_sql"]}
    r = run_expert("capacity", profile, "prompt", adapter=None)
    assert r.result == "一次性结论"
    assert r.tool_calls_count == 0
    assert called["agent"] is False


# ===== 无 tools 声明 → 一次性 LLM (旧路径) =====


def test_expert_without_tools_uses_llm_call(monkeypatch):
    called = {"agent": False, "llm": False}

    def _no_agent(*a, **k):
        called["agent"] = True
        raise AssertionError("无 tools 不应构建 agent")

    def _fake_llm(**kw):
        called["llm"] = True
        assert kw["system"] == "s"
        return ("纯 LLM 结论", {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10})

    monkeypatch.setattr(orchestrator, "_tools_agent", _no_agent)
    monkeypatch.setattr(orchestrator, "llm_call", _fake_llm)
    profile = {"name": "新鲜度专家", "system_prompt": "s"}
    r = run_expert("freshness", profile, "prompt", adapter=_FakeAdapter())
    assert r.result == "纯 LLM 结论"
    assert called == {"agent": False, "llm": True}


# ===== pipeline → orchestrator 参数贯通 =====


def test_health_check_passes_adapter_to_strategy(monkeypatch):
    from dbmeta import pipeline

    captured = {}

    def _fake_strategy(
        experts,
        subject,
        data,
        editor,
        provider,
        progress,
        adapter=None,
        database=None,
        mcp_servers=None,
    ):
        captured["adapter"] = adapter
        captured["database"] = database
        captured["mcp_servers"] = mcp_servers
        return orchestrator.OrchestratorResult(strategy="parallel", final="ok")

    monkeypatch.setattr(pipeline, "collect_snapshot", lambda db, adapter=None: {})
    monkeypatch.setattr(pipeline, "run_parallel", _fake_strategy)
    monkeypatch.setattr(pipeline, "load_experts", lambda: {"editor": {"system_prompt": "s"}})
    adapter = _FakeAdapter()
    pipeline.health_check("mydb", adapter=adapter)
    assert captured["adapter"] is adapter
    assert captured["database"] == "mydb"


# ===== experts.yaml 声明了 tools =====


def test_experts_yaml_declares_tools():
    from dbmeta.pipeline import load_experts

    experts = load_experts()
    assert set(experts["capacity_expert"]["tools"]) == {"list_databases", "list_tables", "run_sql"}
    assert set(experts["freshness_expert"]["tools"]) == {
        "find_stale_tables",
        "list_tables",
        "run_sql",
    }
    assert set(experts["schema_expert"]["tools"]) == {"table_detail", "list_tables", "run_sql"}
    # editor 是汇总角色, 不带工具
    assert not experts["editor"].get("tools")
