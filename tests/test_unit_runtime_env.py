"""单元测试: Web 运行时配置 (RUNTIME_ENV) 路径解析 —— 本地/容器自适应

不需要数据库、LLM、网络。
"""

import os

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import web  # noqa: E402

pytestmark = pytest.mark.unit


def test_explicit_env_wins(monkeypatch, tmp_path):
    """DBMETA_RUNTIME_ENV 显式指定时优先。"""
    target = tmp_path / "custom" / ".env.runtime"
    monkeypatch.setenv("DBMETA_RUNTIME_ENV", str(target))
    assert web._default_runtime_env() == target


def test_container_path_when_app_dir_exists(monkeypatch, tmp_path):
    """容器内 /app 存在 → 沿用 /app/.env.runtime。"""
    container = tmp_path / "app" / ".env.runtime"
    container.parent.mkdir()
    monkeypatch.delenv("DBMETA_RUNTIME_ENV", raising=False)
    monkeypatch.setattr(web, "_CONTAINER_RUNTIME_ENV", container)
    monkeypatch.setattr(os, "name", "posix")
    assert web._default_runtime_env() == container


def test_falls_back_to_project_root_on_windows(monkeypatch):
    """本地 (Windows) 不再解析成 C:\\app\\.env.runtime, 退回项目根。"""
    monkeypatch.delenv("DBMETA_RUNTIME_ENV", raising=False)
    monkeypatch.setattr(os, "name", "nt")
    assert web._default_runtime_env() == web.PROJECT_ROOT / ".env.runtime"


def test_project_root_is_repo_root():
    assert (web.PROJECT_ROOT / "pyproject.toml").is_file()
    assert (web.PROJECT_ROOT / "src" / "dbmeta" / "web.py").is_file()


# ===== 回灌 os.environ (设置页小写键 -> 代码读的大写环境变量) =====


def _use_tmp_runtime_env(monkeypatch, tmp_path, text):
    fp = tmp_path / ".env.runtime"
    fp.write_text(text, encoding="utf-8")
    monkeypatch.setattr(web, "RUNTIME_ENV", fp)
    return fp


def test_load_runtime_env_uppercases_keys(monkeypatch, tmp_path):
    """deepseek_api_key -> DEEPSEEK_API_KEY，否则设置页保存后体检仍报无 provider。"""
    _use_tmp_runtime_env(monkeypatch, tmp_path, "deepseek_api_key=sk-x\nmysql_host=192.0.2.137\n")
    for k in ("DEEPSEEK_API_KEY", "MYSQL_HOST"):
        monkeypatch.delenv(k, raising=False)
    applied = web.load_runtime_env_into_environ()
    assert "DEEPSEEK_API_KEY" in applied
    assert os.environ["DEEPSEEK_API_KEY"] == "sk-x"
    assert os.environ["MYSQL_HOST"] == "192.0.2.137"


def test_load_runtime_env_does_not_override_existing(monkeypatch, tmp_path):
    """显式传入的环境变量优先（Jenkins -e 传入的不能被配置文件盖掉）。"""
    _use_tmp_runtime_env(monkeypatch, tmp_path, "pg_host=from-file\n")
    monkeypatch.setenv("PG_HOST", "from-env")
    assert "PG_HOST" not in web.load_runtime_env_into_environ()
    assert os.environ["PG_HOST"] == "from-env"


def test_load_runtime_env_skips_blank_values(monkeypatch, tmp_path):
    _use_tmp_runtime_env(monkeypatch, tmp_path, "openai_api_key=\nzhipu_api_key=  \n")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    applied = web.load_runtime_env_into_environ()
    assert "OPENAI_API_KEY" not in applied
    assert "OPENAI_API_KEY" not in os.environ
    assert "ZHIPU_API_KEY" not in applied


# ===== 保存语义: 非空=设置, 留空=清除 =====


def test_save_runtime_env_set_and_clear(monkeypatch, tmp_path):
    """非空值写入文件; 空字符串删除既有键 (修复设置页预填 ollama 默认值导致的 auto 误选)。"""
    _use_tmp_runtime_env(
        monkeypatch,
        tmp_path,
        "deepseek_api_key=sk-old\nollama_base_url=http://localhost:11434/v1\n",
    )
    saved, cleared = web._save_runtime_env(
        {"deepseek_api_key": "sk-new", "ollama_base_url": "", "llm_provider": "deepseek"}
    )
    assert sorted(saved) == ["deepseek_api_key", "llm_provider"]
    assert cleared == ["ollama_base_url"]
    content = web._load_runtime_env()
    assert content["deepseek_api_key"] == "sk-new"
    assert "ollama_base_url" not in content
    assert content["llm_provider"] == "deepseek"


def test_save_runtime_env_clear_missing_key_is_noop(monkeypatch, tmp_path):
    _use_tmp_runtime_env(monkeypatch, tmp_path, "llm_provider=auto\n")
    saved, cleared = web._save_runtime_env({"zhipu_api_key": ""})
    assert saved == []
    assert cleared == []
    assert web._load_runtime_env() == {"llm_provider": "auto"}
