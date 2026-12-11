"""单元测试：orchestrator 编排逻辑（不连真实 LLM，用 monkeypatch）"""

import os

import pytest

pytestmark = pytest.mark.unit

from dbmeta import orchestrator
from dbmeta.orchestrator import (
    AgentResult,
    OrchestratorResult,
    run_expert,
    run_parallel,
    run_sequential,
)


def _fake_provider(name="zhipu", url="http://test", key="k", model="m"):
    return (url, key, model)


class _FakeRouter:
    """假装 LLM 的路由器：按脚本返回值。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def call(self, system, user, provider="auto", **kw):
        text = self.script.pop(0) if self.script else ""
        self.calls += 1
        return text, {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
            "duration_ms": 100,
            "model": "fake",
            "provider": "test",
        }


def _experts_simple():
    return {
        "a": {"name": "专家A", "role": "executor", "system_prompt": "A"},
        "b": {"name": "专家B", "role": "executor", "system_prompt": "B"},
        "editor": {"name": "主编", "role": "editor", "system_prompt": "E"},
    }


class TestRunExpert:
    def test_returns_agent_result(self, monkeypatch):
        monkeypatch.setattr(orchestrator, "get_provider", _fake_provider)
        monkeypatch.setattr(
            orchestrator,
            "llm_call",
            lambda *a, **kw: (
                "结论A",
                {
                    "prompt_tokens": 1,
                    "completion_tokens": 2,
                    "total_tokens": 3,
                    "duration_ms": 50,
                    "model": "m",
                    "provider": "p",
                },
            ),
        )
        r = run_expert("a", _experts_simple()["a"], "输入")
        assert isinstance(r, AgentResult)
        assert r.name == "a"
        assert r.result == "结论A"
        assert r.tokens_out == 2

    def test_progress_callback(self, monkeypatch):
        msgs = []
        monkeypatch.setattr(orchestrator, "get_provider", _fake_provider)
        monkeypatch.setattr(
            orchestrator,
            "llm_call",
            lambda *a, **kw: (
                "r",
                {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "duration_ms": 10,
                    "model": "m",
                    "provider": "p",
                },
            ),
        )
        run_expert("a", _experts_simple()["a"], "x", progress=msgs.append)
        assert any("开始" in m for m in msgs)
        assert any("完成" in m for m in msgs)


class TestParallel:
    def test_aggregates_expert_results(self, monkeypatch):
        monkeypatch.setattr(orchestrator, "get_provider", _fake_provider)
        # 3 次专家调用 + 1 次主编
        script = ["A结论", "B结论", "主编汇总报告"]
        calls = {"n": 0}

        def fake_llm(system, user, provider="auto", **kw):
            text = script[calls["n"]]
            calls["n"] += 1
            return text, {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "duration_ms": 10,
                "model": "m",
                "provider": "p",
            }

        monkeypatch.setattr(orchestrator, "llm_call", fake_llm)
        result = run_parallel(
            _experts_simple(), "test_db", {"databases": "data"}, _experts_simple()["editor"]
        )
        assert result.strategy == "parallel"
        assert len(result.experts) == 2
        assert {r.name for r in result.experts} == {"a", "b"}
        assert result.final == "主编汇总报告"
        assert calls["n"] == 3

    def test_empty_experts_returns_error(self, monkeypatch):
        monkeypatch.setattr(orchestrator, "get_provider", _fake_provider)
        result = run_parallel(
            {"editor": {"name": "E", "role": "editor", "system_prompt": "E"}},
            "x",
            {},
            {"name": "E", "role": "editor", "system_prompt": "E"},
        )
        assert "错误" in result.final


class TestSequential:
    def test_each_expert_sees_previous(self, monkeypatch):
        """专家 B 的输入应包含 A 的结论（链式传递）"""
        monkeypatch.setattr(orchestrator, "get_provider", _fake_provider)
        captured_users = []

        def fake_llm(system, user, provider="auto", **kw):
            captured_users.append(user)
            return f"结论_{len(captured_users)}", {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "duration_ms": 10,
                "model": "m",
                "provider": "p",
            }

        monkeypatch.setattr(orchestrator, "llm_call", fake_llm)
        run_sequential(_experts_simple(), "x", {"k": "v"}, _experts_simple()["editor"])
        # 至少 3 次调用（A、B、editor）
        assert len(captured_users) >= 3
        # 第一个专家看不到前序
        assert "前序" not in captured_users[0]
        # 第二个专家的 user 应包含第一个的结论
        assert any("A结论" in u or "结论_1" in u for u in captured_users[1:3])


class TestLlmCallContent:
    def test_reasoning_content_fallback_and_think_strip(self, monkeypatch):
        """推理模型 (glm-5.3-flash) content 为空 -> 回退 reasoning_content, 并剥离 <think>。"""
        from types import SimpleNamespace

        captured = {}

        class _Msg:
            content = ""
            reasoning_content = "<think>深度思考…</think>答案: 42"

        class _Choice:
            message = _Msg()

        class _Resp:
            choices = [_Choice()]
            usage = SimpleNamespace(prompt_tokens=1, completion_tokens=2, total_tokens=3)

        class _Completions:
            @staticmethod
            def create(**kwargs):
                captured.update(kwargs)
                return _Resp()

        class _Chat:
            completions = _Completions()

        class _Client:
            def __init__(self, **kw):
                pass

            chat = _Chat()

        monkeypatch.setattr(orchestrator, "OpenAI", _Client)
        monkeypatch.setenv("ZHIPU_API_KEY", "sk-z")
        monkeypatch.delenv("ZHIPU_MODEL", raising=False)
        monkeypatch.delenv("ZHIPU_BASE_URL", raising=False)
        content, usage = orchestrator.llm_call(system="s", user="u", provider="zhipu")
        assert content == "答案: 42"
        assert usage["model"] == "glm-5.3-flash"


def test_zhipu_default_model_is_flash():
    assert orchestrator._DEFAULT_MODEL["zhipu"] == "glm-5.3-flash"


class TestProviderFallback:
    def test_get_provider_auto(self, monkeypatch):
        monkeypatch.setenv("ZHIPU_BASE_URL", "")
        monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
        url, key, model = orchestrator.get_provider("auto")
        assert "openai" in url
        assert model == "gpt-4o-mini"

    def test_get_provider_no_config_raises(self, monkeypatch):
        for k in ("ZHIPU_BASE_URL", "OPENAI_BASE_URL", "DEEPSEEK_BASE_URL"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
        with pytest.raises(RuntimeError):
            orchestrator.get_provider("auto")

    def test_explicit_provider_uses_default_url_and_model(self, monkeypatch):
        """设置页只让填 API Key: 点名 deepseek 时应补上默认 base_url/model。"""
        for k in ("DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "ZHIPU_API_KEY", "OPENAI_API_KEY"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        url, key, model = orchestrator.get_provider("deepseek")
        assert url == "https://api.deepseek.com/v1"
        assert key == "sk-test"
        assert model == "deepseek-chat"

    def test_auto_does_not_silently_pick_ollama(self, monkeypatch):
        """auto 模式不套用默认值: 没配 ollama 的机器不该被静默选中 ollama。"""
        for k in (
            "ZHIPU_BASE_URL",
            "ZHIPU_API_KEY",
            "ZHIPU_MODEL",
            "OPENAI_BASE_URL",
            "OPENAI_API_KEY",
            "OPENAI_MODEL",
            "DEEPSEEK_BASE_URL",
            "DEEPSEEK_API_KEY",
            "DEEPSEEK_MODEL",
            "OLLAMA_BASE_URL",
        ):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("OLLAMA_MODEL", "qwen3:0.6b")
        with pytest.raises(RuntimeError):
            orchestrator.get_provider("auto")

    def test_minimax_explicit_uses_default(self, monkeypatch):
        """MiniMax (TokenPlan 订阅): 点名时应补默认 base_url/model。"""
        monkeypatch.delenv("MINIMAX_BASE_URL", raising=False)
        monkeypatch.delenv("MINIMAX_MODEL", raising=False)
        monkeypatch.setenv("MINIMAX_API_KEY", "mm-test")
        url, key, model = orchestrator.get_provider("minimax")
        assert url == "https://api.minimaxi.com/v1"
        assert key == "mm-test"
        assert model == "MiniMax-M2"

    def test_non_ascii_key_rejected_with_clear_message(self, monkeypatch):
        """Key 混入中文(如「密钥：xxx」整段粘贴)→ 进 Authorization 头会崩, 必须早失败+人话报错。"""
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-密钥：xxx")
        with pytest.raises(RuntimeError, match="非法字符"):
            orchestrator.get_provider("deepseek")
