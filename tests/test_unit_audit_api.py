"""单元测试: 审计 API (/api/audit, /api/audit/export) 与 request-id 响应头。"""

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import audit, web  # noqa: E402
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    audit.set_resolver(lambda: tmp_path / "audit.db")
    audit.init()
    a = create_app()
    a.config.update(TESTING=True)
    c = a.test_client()
    c.post("/api/login", json={"username": "admin", "password": "dbmeta"})
    return c


def test_audit_api_returns_entries(client):
    client.post(
        "/api/connections", json={"name": "c1", "db_type": "mysql", "host": "h", "port": 3306}
    )
    r = client.get("/api/audit?action=connection")
    assert r.status_code == 200
    body = r.get_json()
    assert body["total"] >= 1
    entry = body["entries"][0]
    assert entry["action"] == "connection.upsert"
    assert entry["user"] == "admin"
    assert entry["detail"]["host"] == "h"


def test_audit_api_export_csv(client):
    client.post(
        "/api/connections", json={"name": "c1", "db_type": "mysql", "host": "h", "port": 3306}
    )
    r = client.get("/api/audit/export")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    assert "time,user,ip,action" in text.splitlines()[0]
    assert "connection.upsert" in text


def test_audit_api_bad_limit(client):
    assert client.get("/api/audit?limit=abc").status_code == 400


def test_request_id_header_echoed(client):
    r = client.get("/api/health", headers={"X-Request-ID": "my-rid-123"})
    assert r.headers.get("X-Request-ID") == "my-rid-123"


def test_request_id_generated(client):
    r = client.get("/api/health")
    assert r.headers.get("X-Request-ID")


def test_login_audited(client, monkeypatch, tmp_path):
    """登录失败必须留审计 (denied)。需开启认证。"""
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "1")
    monkeypatch.setenv("DBMETA_AUTH_USER", "admin")
    monkeypatch.setenv("DBMETA_AUTH_PASSWORD", "right-pw")
    audit.set_resolver(lambda: tmp_path / "audit.db")
    app = create_app()
    app.config.update(TESTING=True)
    c = app.test_client()
    assert (
        c.post("/api/login", json={"username": "admin", "password": "right-pw"}).status_code == 200
    )
    r = c.post("/api/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401
    rows = c.get("/api/audit?action=auth.login").get_json()["entries"]
    assert any(e["status"] == "denied" for e in rows)


def test_settings_update_audited_without_secrets(client):
    client.post("/api/settings", json={"deepseek_api_key": "sk-secret-value"})
    rows = client.get("/api/audit?action=settings.update").get_json()["entries"]
    assert rows
    assert "sk-secret-value" not in str(rows)
    assert rows[0]["detail"]["saved"] == ["deepseek_api_key"]
