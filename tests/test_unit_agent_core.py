"""单元测试: agent 薄内核 (tool_registry / agent 循环 / router) — mock LLM, 无网络。"""

import pytest

from dbmeta.agent_core import Agent, LLMRouter, ToolRegistry
from dbmeta.agent_core.router import is_reasoning_model

pytestmark = pytest.mark.unit


# ===== ToolRegistry =====


def test_schema_from_signature():
    reg = ToolRegistry()

    @reg.tool(description="查询表")
    def list_tables(database: str, limit: int = 50) -> dict:
        """列表演示。

        database: 库名
        """
        return {"database": database, "limit": limit}

    schemas = reg.get_schemas()
    assert len(schemas) == 1
    fn = schemas[0]["function"]
    assert fn["name"] == "list_tables"
    assert fn["description"] == "查询表"
    params = fn["parameters"]
    assert params["properties"]["database"]["type"] == "string"
    assert params["properties"]["limit"]["type"] == "integer"
    assert params["properties"]["limit"]["default"] == 50
    assert params["required"] == ["database"]


def test_execute_coerces_types_and_wraps_errors():
    reg = ToolRegistry()

    @reg.tool(description="d")
    def f(n: int, flag: bool = False) -> dict:
        return {"n": n, "flag": flag}

    out = reg.execute("f", {"n": "42", "flag": "yes"})
    assert '"n": 42' in out and '"flag": true' in out

    bad = reg.execute("missing", {})
    assert "error" in bad

    @reg.tool(description="boom")
    def boom() -> dict:
        raise RuntimeError("炸了")

    out2 = reg.execute("boom", {})
    assert "error" in out2 and "炸了" in out2


def test_get_schemas_filters_enabled():
    reg = ToolRegistry()

    @reg.tool(description="a")
    def a() -> dict:
        return {}

    @reg.tool(description="b")
    def b() -> dict:
        return {}

    assert len(reg.get_schemas(["a"])) == 1
    assert len(reg.get_schemas()) == 2


# ===== Agent (ReAct) =====


class _FakeRouter(LLMRouter):
    """按脚本返回 (content, tool_calls, usage) 的假路由。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def call(self, messages, tools=None, tool_choice="auto", temperature=None, max_tokens=4000):
        self.calls.append({"messages": messages, "tools": tools})
        if self.script:
            return self.script.pop(0)
        return ("最终答案", [], {"total_tokens": 1})


def test_agent_loop_calls_tool_then_answers():
    reg = ToolRegistry()

    @reg.tool(description="取库清单")
    def list_databases() -> dict:
        return {"databases": ["db1"]}

    router = _FakeRouter(
        [
            ("", [{"id": "t1", "name": "list_databases", "arguments": {}}], {}),
            ("库里有 db1", [], {"total_tokens": 5}),
        ]
    )
    agent = Agent(router=router, registry=reg, system_prompt="s", max_iterations=4)
    res = agent.run("有哪些库")
    assert res["result"] == "库里有 db1"
    assert res["tool_calls_count"] == 1
    assert res["iterations"] == 2
    # 每轮都带上工具 schema (模型可继续调工具)
    assert router.calls[0]["tools"]
    assert router.calls[1]["tools"]
    # 轨迹里有工具步骤
    steps = [s for s in res["trajectory"] if s.get("role") == "tool"]
    assert steps and steps[0]["name"] == "list_databases"


def test_agent_forces_summary_at_max_iterations():
    reg = ToolRegistry()

    @reg.tool(description="t")
    def t() -> dict:
        return {"ok": True}

    # 一直返回 tool_calls, 直到上限
    router = _FakeRouter(
        [("", [{"id": f"t{i}", "name": "t", "arguments": {}}], {}) for i in range(5)]
    )
    agent = Agent(router=router, registry=reg, system_prompt="s", max_iterations=2)
    res = agent.run("loop")
    assert res["iterations"] == 2
    assert res["trajectory"][-1]["iter"] == "final"


def test_agent_passes_history_as_messages():
    reg = ToolRegistry()

    @reg.tool(description="t")
    def t() -> dict:
        return {}

    router = _FakeRouter([("ok", [], {})])
    agent = Agent(router=router, registry=reg, system_prompt="s", max_iterations=2)
    agent.run("新问题", history=[{"role": "user", "content": "旧问题"}])
    msgs = router.calls[0]["messages"]
    assert msgs[0]["role"] == "system"
    assert any(m["content"] == "旧问题" for m in msgs)


# ===== Router =====


def test_is_reasoning_model():
    assert is_reasoning_model("glm-5.3-flash")
    assert is_reasoning_model("MiniMax-M3")
    assert is_reasoning_model("deepseek-v4-pro")
    assert not is_reasoning_model("gpt-4o-mini")
    assert not is_reasoning_model("qwen3:0.6b")


# ===== 推理模型内容提取 (think 标签 / reasoning_content 兜底) =====


def test_extract_content_strips_think_tag():
    from dbmeta.agent_core.router import _extract_content

    class M:
        content = "<think>深度思考过程…</think>\n最终答案在这里"

    assert _extract_content(M()) == "最终答案在这里"


def test_extract_content_falls_back_to_reasoning_content():
    from dbmeta.agent_core.router import _extract_content

    class M:
        content = ""
        reasoning_content = "思考过程…结论: 余额不足"

    assert "结论: 余额不足" in _extract_content(M())


def test_extract_content_think_only_keeps_original():
    """全部内容都在 think 里 → 剥离后为空 → 保留原文兜底。"""
    from dbmeta.agent_core.router import _extract_content

    class M:
        content = "<think>只有思考</think>"

    assert "只有思考" in _extract_content(M())


def test_router_priority_prefers_configured(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "zhipu")
    r = LLMRouter()
    assert r.priority[0] == "zhipu"
    assert "deepseek" in r.priority
