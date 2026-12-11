"""单元测试: POST /api/llm/models 拉取模型列表 — mock OpenAI 客户端, 无网络。"""

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import web  # noqa: E402
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit


class _FakeModel:
    def __init__(self, mid):
        self.id = mid


class _FakeModels:
    def list(self):
        return [_FakeModel("b-model"), _FakeModel("a-model")]


class _FakeClient:
    def __init__(self, base_url=None, api_key=None, timeout=None):
        self.base_url = base_url
        self.api_key = api_key

    @property
    def models(self):
        return _FakeModels()


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    monkeypatch.setattr(web, "OpenAI", _FakeClient)
    a = create_app()
    a.config.update(TESTING=True)
    return a.test_client()


def test_models_sorted_and_explicit_overrides(client):
    r = client.post(
        "/api/llm/models",
        json={"provider": "deepseek", "base_url": "https://x/v1", "api_key": "sk-x"},
    )
    assert r.status_code == 200
    d = r.get_json()
    assert d["models"] == ["a-model", "b-model"]  # 排序
    assert d["base_url"] == "https://x/v1"


def test_models_error_returns_502(client, monkeypatch):
    class BoomClient(_FakeClient):
        @property
        def models(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(web, "OpenAI", BoomClient)
    r = client.post("/api/llm/models", json={"provider": "deepseek"})
    assert r.status_code == 502
    assert "boom" in r.get_json()["error"]


def test_models_uses_env_provider_defaults(client, monkeypatch):
    """body 不带 base_url 时, 走 get_provider 的 env/默认值解析 (显式点名 provider)。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    # conftest 可能从 .env.example 带入 DEEPSEEK_BASE_URL (CI 环境), 显式清掉保证确定性
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    r = client.post("/api/llm/models", json={"provider": "deepseek"})
    assert r.status_code == 200
    assert r.get_json()["base_url"] == "https://api.deepseek.com/v1"


def test_models_bad_provider_returns_502(client, monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    for k in ("ZHIPU_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "MINIMAX_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    for k in (
        "ZHIPU_BASE_URL",
        "OPENAI_BASE_URL",
        "DEEPSEEK_BASE_URL",
        "MINIMAX_BASE_URL",
        "OLLAMA_BASE_URL",
    ):
        monkeypatch.delenv(k, raising=False)
    r = client.post("/api/llm/models", json={})
    assert r.status_code == 502
