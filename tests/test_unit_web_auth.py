"""单元测试: Web 认证 (登录 / 退出 / 守卫 / SPA fallback)

不需要数据库、LLM、网络。
"""

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import web  # noqa: E402
from dbmeta.web import ANON_USER, create_app  # noqa: E402

pytestmark = pytest.mark.unit

USER = "tester"
PWD = "s3cret-pwd"


@pytest.fixture()
def app(monkeypatch):
    monkeypatch.setenv("DBMETA_AUTH_USER", USER)
    monkeypatch.setenv("DBMETA_AUTH_PASSWORD", PWD)
    monkeypatch.setenv("DBMETA_SECRET_KEY", "test-secret")
    monkeypatch.delenv("DBMETA_AUTH_ENABLED", raising=False)
    a = create_app()
    a.config.update(TESTING=True)
    return a


@pytest.fixture()
def client(app):
    return app.test_client()


# ===== 白名单 / 守卫 =====
def test_health_is_public(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.get_json()["status"] == "ok"


def test_protected_api_requires_login(client):
    r = client.get("/api/reports")
    assert r.status_code == 401
    assert r.get_json()["code"] == "UNAUTHORIZED"


def test_me_anonymous(client):
    r = client.get("/api/me")
    assert r.status_code == 200
    body = r.get_json()
    assert body["authenticated"] is False
    assert body["auth_enabled"] is True


# ===== 登录 =====
def test_login_wrong_password(client):
    r = client.post("/api/login", json={"username": USER, "password": "bad"})
    assert r.status_code == 401
    assert "密码" in r.get_json()["error"]


def test_login_wrong_user(client):
    r = client.post("/api/login", json={"username": "nobody", "password": PWD})
    assert r.status_code == 401


def test_login_empty_body(client):
    r = client.post("/api/login", json={})
    assert r.status_code == 401


def test_login_then_access(client):
    r = client.post("/api/login", json={"username": USER, "password": PWD})
    assert r.status_code == 200
    assert r.get_json()["username"] == USER

    assert client.get("/api/me").get_json()["authenticated"] is True
    assert client.get("/api/reports").status_code == 200


def test_login_accepts_form_encoded(client):
    r = client.post("/api/login", data={"username": USER, "password": PWD})
    assert r.status_code == 200
    assert client.get("/api/reports").status_code == 200


def test_session_survives_followup_requests(client):
    client.post("/api/login", json={"username": USER, "password": PWD})
    for _ in range(3):
        assert client.get("/api/doctor").status_code == 200


# ===== 退出 =====
def test_logout_clears_session(client):
    client.post("/api/login", json={"username": USER, "password": PWD})
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/me").get_json()["authenticated"] is False
    assert client.get("/api/reports").status_code == 401


def test_logout_is_idempotent(client):
    assert client.post("/api/logout").status_code == 200
    assert client.post("/api/logout").status_code == 200


def test_tampered_session_cookie_rejected(app):
    client = app.test_client()
    client.set_cookie("dbmeta_session", "not-a-valid-signed-cookie")
    assert client.get("/api/reports").status_code == 401


# ===== 关闭认证 =====
def test_auth_disabled_allows_access(monkeypatch):
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    a = create_app()
    a.config.update(TESTING=True)
    c = a.test_client()
    assert c.get("/api/reports").status_code == 200
    body = c.get("/api/me").get_json()
    assert body["auth_enabled"] is False
    assert body["authenticated"] is True
    assert body["username"] == ANON_USER


# ===== SPA 深链 fallback (history 模式) =====
@pytest.fixture()
def spa_client(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text('<!doctype html><div id="app"></div>', encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "a.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setattr(web, "WEBUI_DIST", tmp_path)
    a = web.create_app()
    a.config.update(TESTING=True)
    return a.test_client()


def test_spa_deeplink_falls_back_to_index(spa_client):
    for path in ("/webui/login", "/webui/dashboard", "/webui/reports/x.md"):
        r = spa_client.get(path)
        assert r.status_code == 200, path
        assert b'id="app"' in r.data


def test_spa_serves_real_assets(spa_client):
    r = spa_client.get("/webui/assets/a.js")
    assert r.status_code == 200
    assert b"console.log(1)" in r.data


def test_spa_root_falls_back_to_index(spa_client):
    r = spa_client.get("/")
    assert r.status_code == 200
    assert b'id="app"' in r.data


# ===== DB 错误: 结构化 JSON, 不再裸 500 =====
@pytest.fixture()
def authed_client(app):
    c = app.test_client()
    r = c.post("/api/login", json={"username": USER, "password": PWD})
    assert r.status_code == 200
    return c


def test_databases_db_unavailable_is_structured(authed_client, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(web, "_list_databases", boom)
    r = authed_client.get("/api/databases")
    assert r.status_code == 503
    assert r.mimetype == "application/json"  # 不是 Flask 的 HTML 错误页
    body = r.get_json()
    assert body["code"] == "DB_UNAVAILABLE"
    assert "connection refused" in body["error"]
    assert "MYSQL_HOST" in body["hint"]


def test_databases_bad_db_type_is_400(authed_client, monkeypatch):
    def boom(*_a, **_k):
        raise ValueError("不支持的 DB_TYPE: 'oracle'")

    monkeypatch.setattr(web, "_list_databases", boom)
    r = authed_client.get("/api/databases?db_type=oracle")
    assert r.status_code == 400
    assert r.get_json()["code"] == "BAD_REQUEST"


def test_tables_db_unavailable_is_structured(authed_client, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("could not connect to server")

    monkeypatch.setattr(web, "_list_tables", boom)
    r = authed_client.get("/api/databases/somedb/tables")
    assert r.status_code == 503
    assert r.get_json()["code"] == "DB_UNAVAILABLE"


def test_tables_bad_limit_is_400(authed_client):
    r = authed_client.get("/api/databases/somedb/tables?limit=abc")
    assert r.status_code == 400
    assert r.get_json()["code"] == "BAD_REQUEST"


def test_report_failure_has_code(authed_client, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("llm down")

    monkeypatch.setattr(web, "health_check", boom)
    r = authed_client.post("/api/report", json={"database": "somedb"})
    assert r.status_code == 500
    assert r.get_json()["code"] == "REPORT_FAILED"
