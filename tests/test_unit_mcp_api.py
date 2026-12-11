"""单元测试: MCP 服务管理 API (/api/mcp/servers) — 真子进程握手, 无网络。"""

import sys
from pathlib import Path

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import web  # noqa: E402
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit

FAKE = str(Path(__file__).parent / "fake_mcp_server.py")


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    a = create_app()
    a.config.update(TESTING=True)
    return a.test_client()


def test_mcp_servers_crud(client):
    assert client.get("/api/mcp/servers").get_json()["servers"] == []

    r = client.post(
        "/api/mcp/servers",
        json={
            "name": "fake",
            "command": sys.executable,
            "args": [FAKE],
            "env": {"K": "V"},
            "enabled": True,
        },
    )
    assert r.status_code == 200
    srv = r.get_json()["server"]
    assert srv["name"] == "fake"
    assert srv["args"] == [FAKE]
    assert srv["env"] == {"K": "V"}
    sid = srv["id"]

    servers = client.get("/api/mcp/servers").get_json()["servers"]
    assert len(servers) == 1 and servers[0]["id"] == sid

    # 更新 (同 id)
    r2 = client.post(
        "/api/mcp/servers",
        json={"id": sid, "name": "fake2", "command": sys.executable, "args": [FAKE]},
    )
    assert r2.status_code == 200
    servers = client.get("/api/mcp/servers").get_json()["servers"]
    assert len(servers) == 1 and servers[0]["name"] == "fake2"

    # 删除
    assert client.delete(f"/api/mcp/servers/{sid}").status_code == 200
    assert client.get("/api/mcp/servers").get_json()["servers"] == []
    assert client.delete(f"/api/mcp/servers/{sid}").status_code == 404


def test_mcp_servers_validation(client):
    assert client.post("/api/mcp/servers", json={"name": "", "command": "x"}).status_code == 400
    assert client.post("/api/mcp/servers", json={"name": "x", "command": ""}).status_code == 400
    # args 支持字符串 (按空格切分) 或数组; 其它类型拒绝
    assert (
        client.post(
            "/api/mcp/servers", json={"name": "x", "command": "y", "args": ["--flag", "v"]}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/mcp/servers", json={"name": "x", "command": "y", "args": 123}).status_code
        == 400
    )


def test_mcp_server_test_endpoint(client):
    """测试端点: 真实启动假 server 并列出工具。"""
    r = client.post(
        "/api/mcp/servers/test",
        json={"name": "fake", "command": sys.executable, "args": [FAKE]},
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is True
    assert body["server_info"]["name"] == "fake-mcp"
    assert {t["name"] for t in body["tools"]} >= {"echo", "add"}


def test_mcp_server_test_endpoint_reports_failure(client):
    r = client.post(
        "/api/mcp/servers/test",
        json={"name": "bad", "command": "definitely-not-a-command-xyz"},
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is False
    assert body["error"]
