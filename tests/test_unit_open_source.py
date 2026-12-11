"""单元测试: 开源资产一致性 (compose / CI / 模板 / 种子数据 / .env.example 不漂移)。

防止「文档与代码不一致」这类最常见的开源问题。
"""

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml", reason="需要 pyyaml")

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.unit


def test_compose_services_and_wiring():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    svcs = compose["services"]
    assert {"dbmeta", "mysql", "postgres", "ollama"} <= set(svcs)
    d = svcs["dbmeta"]
    env = d["environment"]
    assert env["DB_TYPE"] == "mysql"
    assert env["MYSQL_HOST"] == "mysql"
    assert env["PG_HOST"] == "postgres"
    assert env["OLLAMA_BASE_URL"].startswith("http://ollama:11434")
    vols = " ".join(d["volumes"])
    assert ":/reports" in vols and ":/data" in vols
    assert d["depends_on"]["mysql"]["condition"] == "service_healthy"
    assert compose.get("volumes")


def test_ci_matrix_and_jobs():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    jobs = ci["jobs"]
    assert {"lint", "test", "frontend", "docker"} <= set(jobs)
    assert jobs["test"]["strategy"]["matrix"]["python-version"][0] == "3.10"


def test_issue_templates_valid():
    d = ROOT / ".github/ISSUE_TEMPLATE"
    files = list(d.glob("*.yml"))
    assert files
    for f in files:
        t = yaml.safe_load(f.read_text(encoding="utf-8"))
        assert "name" in t and "body" in t


def test_seed_sql_contains_expected_tables():
    seed = (ROOT / "demo/seed.sql").read_text(encoding="utf-8")
    for t in ("customers", "products", "orders", "audit_log", "legacy_shipping"):
        assert f"CREATE TABLE IF NOT EXISTS {t}" in seed
    seed_pg = (ROOT / "demo/seed_pg.sql").read_text(encoding="utf-8")
    for t in ("devices", "metrics", "metric_raw"):
        assert f"CREATE TABLE IF NOT EXISTS {t}" in seed_pg


def test_env_example_matches_code_defaults():
    from dbmeta.orchestrator import _DEFAULT_BASE_URL

    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name, url in _DEFAULT_BASE_URL.items():
        assert f"{name.upper()}_BASE_URL" in env_example
        if name in ("zhipu", "deepseek", "minimax"):
            assert url in env_example, f"{name} 默认端点与 .env.example 不一致"


def test_open_source_governance_files_exist():
    for f in ("README.md", "LICENSE", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md"):
        assert (ROOT / f).exists(), f"缺少 {f}"
    for f in (
        "quickstart",
        "architecture",
        "agent",
        "mcp",
        "api",
        "operations",
        "security",
        "development",
    ):
        assert (ROOT / "docs" / f"{f}.md").exists(), f"缺少 docs/{f}.md"
