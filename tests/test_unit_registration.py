"""单元测试: 自助注册开关 / 注册方式 / 邀请码 (生成-消耗-停用) / 防爆破 / 真实 IP — 无网络。"""

import re

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import (
    users,  # noqa: E402
    web,  # noqa: E402
)
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit

# 形如 XXXXX-XXXXX-XXXXX-XXXXX, 且不含易混淆的 0/O/1/I/L/U
_CODE_RE = re.compile(
    r"^[23456789ABCDEFGHJKMNPQRSTVWXYZ]{5}(-[23456789ABCDEFGHJKMNPQRSTVWXYZ]{5}){3}$"
)
_PW = "pw-123456"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUDIT_DB", str(tmp_path / "audit.db"))
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "1")
    monkeypatch.setenv("DBMETA_AUTH_USER", "admin")
    monkeypatch.setenv("DBMETA_AUTH_PASSWORD", "admin-pw")
    monkeypatch.setenv("DBMETA_SECRET_KEY", "test-secret")
    users.set_resolver(lambda: tmp_path / "users.db")
    users.init()
    for u in users.list_users():
        users.delete_user(u["username"])
    return tmp_path


def _app():
    a = create_app()
    a.config.update(TESTING=True)
    return a


@pytest.fixture()
def client(env):
    return _app().test_client()


def _login(c, u, p, headers=None):
    return c.post("/api/login", json={"username": u, "password": p}, headers=headers or {})


def _admin_settings(client, **kv):
    assert _login(client, "admin", "admin-pw").status_code == 200
    r = client.post("/api/settings", json=kv)
    assert r.status_code == 200
    client.post("/api/logout")


def _generate(client, **body):
    """以 admin 身份生成邀请码, 返回码值列表。"""
    assert _login(client, "admin", "admin-pw").status_code == 200
    r = client.post("/api/invite-codes", json=body)
    assert r.status_code == 200, r.get_data(as_text=True)
    client.post("/api/logout")
    return [c["code"] for c in r.get_json()["codes"]]


def _register(c, username, code=None, password=_PW, headers=None):
    body = {"username": username, "password": password}
    if code is not None:
        body["invite_code"] = code
    return c.post("/api/register", json=body, headers=headers or {})


def _user_client(client, username, role):
    """admin 建用户 → 新 client 登录该用户。"""
    assert _login(client, "admin", "admin-pw").status_code == 200
    assert (
        client.post(
            "/api/users", json={"username": username, "password": "u-pw", "role": role}
        ).status_code
        == 200
    )
    client.post("/api/logout")
    c = _app().test_client()
    assert _login(c, username, "u-pw").status_code == 200
    return c


# ===== 开关与注册方式 =====


def test_registration_disabled_by_default(client):
    info = client.get("/api/registration").get_json()
    assert info["enabled"] is False
    r = client.post("/api/register", json={"username": "new1", "password": _PW})
    assert r.status_code == 403


def test_invite_mode_is_default_and_legacy_static_code_is_dead(client):
    """开启注册后默认是邀请码模式; 没有有效邀请码时任何人都注册不了。

    0.12.0 的手填 invite_code 配置已废弃 (可被猜), 不再生效。
    """
    _admin_settings(client, registration_enabled="1", invite_code="TEAM-2026")
    info = client.get("/api/registration").get_json()
    assert info["enabled"] is True
    assert info["mode"] == "invite" and info["invite_required"] is True

    c2 = _app().test_client()
    assert _register(c2, "n1").status_code == 403
    assert _register(c2, "n1", code="TEAM-2026").status_code == 403
    assert _register(c2, "n1", code="wrong").status_code == 403
    assert users.get_user("n1") is None


def test_open_mode_registers_without_code_and_honors_default_role(client):
    _admin_settings(
        client, registration_enabled="1", registration_mode="open", default_role="editor"
    )
    info = client.get("/api/registration").get_json()
    assert info["mode"] == "open" and info["invite_required"] is False

    c2 = _app().test_client()
    r = _register(c2, "new1")
    assert r.status_code == 200 and r.get_json()["role"] == "editor"
    # 注册后自动登录
    assert c2.get("/api/me").get_json()["username"] == "new1"
    assert c2.get("/api/reports").status_code == 200


def test_open_mode_ignores_invite_codes_even_if_present(client):
    _admin_settings(client, registration_enabled="1", registration_mode="open")
    _generate(client, count=2)
    assert _register(_app().test_client(), "free1").status_code == 200


def test_unknown_mode_falls_back_to_invite(client):
    _admin_settings(client, registration_enabled="1", registration_mode="whatever")
    assert client.get("/api/registration").get_json()["invite_required"] is True


# ===== 邀请码: 生成 / 消耗 / 停用 =====


def test_generated_codes_are_random_well_formed_and_unique(client):
    codes = _generate(client, count=50)
    assert len(codes) == 50
    assert all(_CODE_RE.match(c) for c in codes), codes[:3]
    assert len(set(codes)) == 50


def test_generated_code_registers_once_then_is_consumed(client):
    _admin_settings(client, registration_enabled="1")
    (code,) = _generate(client, count=1)
    c2 = _app().test_client()

    assert _register(c2, "alice", code="nope-nope").status_code == 403
    c2.post("/api/logout")
    r = _register(c2, "alice", code=code)
    assert r.status_code == 200 and r.get_json()["role"] == "viewer"
    assert c2.get("/api/me").get_json()["username"] == "alice"
    c2.post("/api/logout")

    # 一次性: 同一个码第二次注册被拒
    assert _register(c2, "mallory", code=code).status_code == 403
    assert users.get_user("mallory") is None

    assert _login(client, "admin", "admin-pw").status_code == 200
    body = client.get("/api/invite-codes").get_json()
    assert body["active"] == 0
    row = body["codes"][0]
    assert row["code"] == code
    assert row["use_count"] == 1 and row["active"] is False
    assert row["used_by"] == ["alice"]


def test_invite_code_input_is_normalized(client):
    _admin_settings(client, registration_enabled="1")
    """小写 / 不带连字符 / 前后带空格 都能通过。"""
    (code,) = _generate(client)
    typed = "  " + code.replace("-", "").lower() + " "
    assert _register(_app().test_client(), "alice", code=typed).status_code == 200


def test_revoked_code_rejected_and_failed_signup_does_not_burn_code(client):
    _admin_settings(client, registration_enabled="1")
    first, second = _generate(client, count=2, max_uses=2)

    assert _login(client, "admin", "admin-pw").status_code == 200
    assert client.delete(f"/api/invite-codes/{first}").status_code == 200
    client.post("/api/logout")
    assert _register(_app().test_client(), "a1", code=first).status_code == 403

    # 用户名已存在 → 400, 且不扣减邀请码次数 (事务回滚)
    assert _register(_app().test_client(), "dup", code=second).status_code == 200
    c3 = _app().test_client()
    assert _register(c3, "dup", code=second).status_code == 400
    c3.post("/api/logout")
    assert _register(c3, "bob", code=second).status_code == 200
    assert _register(c3, "carol", code=second).status_code == 403  # 2 次已用完
    assert users.get_user("carol") is None


def test_max_uses_note_and_used_by(client):
    _admin_settings(client, registration_enabled="1")
    (code,) = _generate(client, count=1, max_uses=2, note="市场部")
    for name in ("u1", "u2"):
        assert _register(_app().test_client(), name, code=code).status_code == 200
    assert _register(_app().test_client(), "u3", code=code).status_code == 403

    assert _login(client, "admin", "admin-pw").status_code == 200
    row = client.get("/api/invite-codes").get_json()["codes"][0]
    assert row["note"] == "市场部"
    assert row["max_uses"] == 2 and row["use_count"] == 2
    assert row["used_by"] == ["u1", "u2"] and row["active"] is False

    # 备注可改 (分配给谁), 码值不可改
    r = client.put(f"/api/invite-codes/{code}", json={"note": "张三"})
    assert r.status_code == 200 and r.get_json()["code"]["note"] == "张三"
    assert client.put("/api/invite-codes/NOPE-NOPE", json={"note": "x"}).status_code == 404
    assert client.delete("/api/invite-codes/NOPE-NOPE").status_code == 404


def test_generate_validates_input(client):
    assert _login(client, "admin", "admin-pw").status_code == 200
    url = "/api/invite-codes"
    assert client.post(url, json={"count": 0}).status_code == 400
    assert client.post(url, json={"count": 101}).status_code == 400
    assert client.post(url, json={"count": "abc"}).status_code == 400
    assert client.post(url, json={"max_uses": 0}).status_code == 400
    assert client.post(url, json={"max_uses": 1001}).status_code == 400
    assert client.post(url, json={"count": 1, "max_uses": 1}).status_code == 200


# ===== 权限: 邀请码只对 admin =====


def test_invite_codes_admin_only(client):
    codes_before = _generate(client, count=1)
    anon = _app().test_client()
    assert anon.get("/api/invite-codes").status_code == 401
    assert anon.post("/api/invite-codes", json={"count": 1}).status_code == 401

    for name, role in (("ed", "editor"), ("vw", "viewer")):
        c = _user_client(client, name, role)
        assert c.get("/api/invite-codes").status_code == 403, role
        assert c.post("/api/invite-codes", json={"count": 5}).status_code == 403, role
        assert c.delete(f"/api/invite-codes/{codes_before[0]}").status_code == 403, role
        assert c.put(f"/api/invite-codes/{codes_before[0]}", json={"note": "x"}).status_code == 403

    assert _login(client, "admin", "admin-pw").status_code == 200
    body = client.get("/api/invite-codes").get_json()
    assert [c["code"] for c in body["codes"]] == codes_before
    assert body["active"] == 1


def test_generated_code_not_leaked_in_audit_log(client):
    _admin_settings(client, registration_enabled="1")
    """审计日志 viewer 可读, 所以不能把邀请码写进去。"""
    (code,) = _generate(client)
    _register(_app().test_client(), "alice", code=code)
    for name, role in (("vw", "viewer"),):
        c = _user_client(client, name, role)
        entries = c.get("/api/audit?limit=200").get_json()["entries"]
        text = repr(entries)
        assert code not in text
        assert code.replace("-", "") not in text
        assert any(e["action"] == "invite.generate" for e in entries)
        reg = [
            e for e in entries if e["action"] == "user.register" and e.get("resource") == "alice"
        ]
        assert reg and reg[0]["detail"]["invite_id"] == 1
        assert reg[0]["user"] == "alice"  # 审计要记清是谁注册的, 不能是 anonymous


# ===== 防爆破 =====


def test_register_rate_limited_per_client_ip(client):
    _admin_settings(client, registration_enabled="1")
    _generate(client, count=5)
    a = _app()
    a.config.update(TESTING=True, REGISTER_FAIL_LIMIT=3)
    c = a.test_client()

    for _ in range(3):
        assert _register(c, "x1", code="wrong-wrong").status_code == 403
    assert _register(c, "x1", code="wrong-wrong").status_code == 429

    # 正确的邀请码在封禁期内同样被拒 (先判限流再验码)
    (good,) = _generate(c, count=1)
    assert _register(c, "x1", code=good).status_code == 429

    # 换一个客户端 IP 不受影响 (按真实 IP 隔离)
    other = a.test_client()
    r = _register(other, "y1", code=good, headers={"X-Real-IP": "203.0.113.9"})
    assert r.status_code == 200


def test_open_mode_is_not_rate_limited(client):
    """开放注册没有要猜的秘密, 不做邀请码失败限流。"""
    _admin_settings(client, registration_enabled="1", registration_mode="open")
    a = _app()
    a.config.update(TESTING=True, REGISTER_FAIL_LIMIT=1)
    c = a.test_client()
    assert _register(c, "a1").status_code == 200
    c.post("/api/logout")
    assert _register(c, "a2").status_code == 200


# ===== 真实客户端 IP (前置反代) =====


def test_client_ip_uses_last_trusted_hop(client):
    assert (
        _login(client, "admin", "admin-pw", headers={"X-Real-IP": "203.0.113.9"}).status_code == 200
    )
    client.post("/api/logout")
    # 没有 X-Real-IP 时取 X-Forwarded-For 最后一段; 首段可被客户端伪造, 不能用
    assert (
        _login(
            client,
            "admin",
            "admin-pw",
            headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.10"},
        ).status_code
        == 200
    )

    entries = client.get("/api/audit?limit=50").get_json()["entries"]
    ips = [e["ip"] for e in entries if e["action"] == "auth.login"]
    assert "203.0.113.9" in ips
    assert "203.0.113.10" in ips
    assert "1.1.1.1" not in ips


# ===== 入参校验 (沿用) =====


def test_register_rejects_bad_username_and_short_password(client):
    _admin_settings(client, registration_enabled="1", registration_mode="open")
    c2 = _app().test_client()
    assert _register(c2, "bad name!").status_code == 400
    assert _register(c2, "ok", password="123").status_code == 400
    # 非 JSON body 不应 500
    assert c2.post("/api/register", data="not json", content_type="text/plain").status_code == 400


def test_register_duplicate_username(client):
    _admin_settings(client, registration_enabled="1", registration_mode="open")
    c2 = _app().test_client()
    assert _register(c2, "dup").status_code == 200
    c2.post("/api/logout")
    assert _register(c2, "dup").status_code == 400


def test_registration_closed_when_auth_disabled(env, monkeypatch):
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    c = _app().test_client()
    assert c.get("/api/registration").get_json()["enabled"] is False
