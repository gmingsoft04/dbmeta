"""单元测试: 多用户 / 角色 / 修改密码 / 忘记密码 — 无网络。"""

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import (
    users,  # noqa: E402
    web,  # noqa: E402
)
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "1")
    monkeypatch.setenv("DBMETA_AUTH_USER", "admin")
    monkeypatch.setenv("DBMETA_AUTH_PASSWORD", "admin-pw")
    monkeypatch.setenv("DBMETA_SECRET_KEY", "test-secret")
    users.set_resolver(lambda: tmp_path / "users.db")
    users.init()
    # 清空用户库, 让 bootstrap 每次重新导入 admin
    for u in users.list_users():
        users.delete_user(u["username"])
    return tmp_path


@pytest.fixture()
def client(env):
    a = create_app()
    a.config.update(TESTING=True)
    return a.test_client()


def _logged_client(username, password):
    """新建一个 app + client 并以指定账号登录 (多用户隔离 session)。"""
    a = create_app()
    a.config.update(TESTING=True)
    c = a.test_client()
    r = _login(c, username, password)
    assert r.status_code == 200, r.get_data(as_text=True)
    return c


def _login(c, u, p):
    return c.post("/api/login", json={"username": u, "password": p})


# ===== bootstrap 与登录 =====


def test_bootstrap_imports_env_admin(client):
    r = _login(client, "admin", "admin-pw")
    assert r.status_code == 200
    assert r.get_json()["role"] == "admin"


def test_login_wrong_password(client):
    assert _login(client, "admin", "wrong").status_code == 401


# ===== 角色权限 =====


def test_role_guards(client):
    assert _login(client, "admin", "admin-pw").status_code == 200
    # admin 创建 editor / viewer
    assert (
        client.post(
            "/api/users", json={"username": "ed", "password": "ed-pw", "role": "editor"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/users", json={"username": "vw", "password": "vw-pw", "role": "viewer"}
        ).status_code
        == 200
    )

    # editor: 可发起对话(参数校验路径), 不可改设置 / 管用户
    c2 = _logged_client("ed", "ed-pw")
    assert c2.post("/api/settings", json={"x": "1"}).status_code == 403
    assert c2.get("/api/users").status_code == 403
    assert c2.post("/api/chat", json={"question": ""}).status_code == 400  # 过守卫, 参数错

    # viewer: 不可发起对话, 可 GET 只读
    c3 = _logged_client("vw", "vw-pw")
    assert c3.post("/api/chat", json={"question": "q"}).status_code == 403
    assert c3.get("/api/reports").status_code == 200
    assert c3.get("/api/users").status_code == 403


def test_disabled_user_cannot_login(client):
    _login(client, "admin", "admin-pw")
    client.post("/api/users", json={"username": "x", "password": "x-pw", "role": "viewer"})
    client.put("/api/users/x", json={"enabled": False})
    c2 = create_app()
    c2.config.update(TESTING=True)
    assert _login(c2.test_client(), "x", "x-pw").status_code == 401


def test_admin_self_protection(client):
    _login(client, "admin", "admin-pw")
    assert client.put("/api/users/admin", json={"role": "viewer"}).status_code == 400
    assert client.put("/api/users/admin", json={"enabled": False}).status_code == 400
    assert client.delete("/api/users/admin").status_code == 400


# ===== 修改密码 =====


def test_change_own_password(client):
    _login(client, "admin", "admin-pw")
    r = client.post(
        "/api/me/password", json={"old_password": "admin-pw", "new_password": "new-pw-123"}
    )
    assert r.status_code == 200
    c2 = create_app()
    c2.config.update(TESTING=True)
    c2 = c2.test_client()
    assert _login(c2, "admin", "admin-pw").status_code == 401
    assert _login(c2, "admin", "new-pw-123").status_code == 200


def test_change_password_wrong_old(client):
    _login(client, "admin", "admin-pw")
    r = client.post("/api/me/password", json={"old_password": "bad", "new_password": "new-pw-123"})
    assert r.status_code == 400


def test_change_password_too_short(client):
    _login(client, "admin", "admin-pw")
    r = client.post("/api/me/password", json={"old_password": "admin-pw", "new_password": "123"})
    assert r.status_code == 400


def test_non_admin_can_change_own_password(client):
    """回归: editor 改自己密码曾被角色守卫 403 (自助操作必须对所有登录角色放行)。"""
    _login(client, "admin", "admin-pw")
    client.post("/api/users", json={"username": "ed2", "password": "ed2-pw", "role": "editor"})
    c = _logged_client("ed2", "ed2-pw")
    r = c.post("/api/me/password", json={"old_password": "ed2-pw", "new_password": "ed2-new-pw"})
    assert r.status_code == 200, r.get_data(as_text=True)


# ===== 忘记密码 (令牌) =====


def test_reset_password_with_token(client):
    _login(client, "admin", "admin-pw")
    client.post("/api/users", json={"username": "u2", "password": "u2-pw", "role": "viewer"})
    r = client.post("/api/users/u2/reset-token")
    assert r.status_code == 200
    token = r.get_json()["token"]

    # 无需登录即可用令牌重置
    c2 = create_app().test_client()
    r2 = c2.post("/api/reset-password", json={"token": token, "new_password": "reset-pw-1"})
    assert r2.status_code == 200
    assert _login(c2, "u2", "reset-pw-1").status_code == 200
    # 令牌一次性
    r3 = c2.post("/api/reset-password", json={"token": token, "new_password": "again-pw-1"})
    assert r3.status_code == 400


def test_reset_password_invalid_token(client):
    r = client.post("/api/reset-password", json={"token": "bogus", "new_password": "reset-pw-1"})
    assert r.status_code == 400


# ===== 敏感配置的读取权限 =====


def test_sensitive_config_readable_only_by_admin(client):
    """运行时配置 (LLM Key) / MCP 配置 (env 含第三方 token) 只对 admin 可读。

    回归: 0.12.0 及之前 GET 默认所有角色可读, viewer 也能导出全部 API Key。
    """
    assert _login(client, "admin", "admin-pw").status_code == 200
    assert (
        client.post("/api/settings", json={"deepseek_api_key": "sk-secret-value"}).status_code
        == 200
    )
    assert client.post("/api/mcp/servers", json={"name": "x", "command": "y"}).status_code == 200
    client.post("/api/logout")

    c_admin = _logged_client("admin", "admin-pw")
    assert c_admin.get("/api/settings").status_code == 200
    assert c_admin.get("/api/mcp/servers").status_code == 200

    assert _login(client, "admin", "admin-pw").status_code == 200
    client.post("/api/users", json={"username": "ed2", "password": "ed-pw", "role": "editor"})
    client.post("/api/users", json={"username": "vw2", "password": "vw-pw", "role": "viewer"})

    for name, pw in (("ed2", "ed-pw"), ("vw2", "vw-pw")):
        c = _logged_client(name, pw)
        assert c.get("/api/settings").status_code == 403, name
        assert c.get("/api/mcp/servers").status_code == 403, name


def test_connection_password_hidden_from_viewer(client):
    """连接列表所有角色可读 (填选择器), 但数据库密码对 viewer 脱敏。"""
    conn = {"name": "c1", "db_type": "mysql", "host": "h", "port": 3306, "password": "db-secret"}
    assert _login(client, "admin", "admin-pw").status_code == 200
    assert client.post("/api/connections", json=conn).status_code == 200
    client.post("/api/users", json={"username": "ed3", "password": "ed-pw", "role": "editor"})
    client.post("/api/users", json={"username": "vw3", "password": "vw-pw", "role": "viewer"})

    def first_conn(c):
        return c.get("/api/connections").get_json()["connections"][0]

    assert first_conn(_logged_client("admin", "admin-pw"))["password"] == "db-secret"
    assert first_conn(_logged_client("ed3", "ed-pw"))["password"] == "db-secret"
    vw = first_conn(_logged_client("vw3", "vw-pw"))
    assert vw["password"] == "******"
    assert vw["host"] == "h" and vw["name"] == "c1"  # 其余字段照常可读


# ===== users 模块单元 =====


def test_hash_and_verify():
    h = users.hash_password("s3cret")
    assert h.startswith("pbkdf2_sha256$")
    assert users.verify_password("s3cret", h)
    assert not users.verify_password("wrong", h)
    assert not users.verify_password("x", "garbage")


def test_create_duplicate_user_raises():
    users.delete_user("dup") if users.get_user("dup") else None
    users.create_user("dup", "pw", "viewer")
    with pytest.raises(ValueError):
        users.create_user("dup", "pw2", "viewer")
    users.delete_user("dup")


def test_create_invalid_role_raises():
    with pytest.raises(ValueError):
        users.create_user("badrole", "pw", "superuser")
