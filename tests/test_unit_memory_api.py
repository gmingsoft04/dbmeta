"""单元测试: 记忆库管理 API (/api/memories) — 列表/过滤/删除/清空, 无网络。"""

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import audit as audit_mod
from dbmeta import chatstore, web  # noqa: E402
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    audit_mod.set_resolver(lambda: tmp_path / "audit.db")
    audit_mod.init()
    a = create_app()
    a.config.update(TESTING=True)
    return a.test_client()


def _seed_via_store(tmp_path):
    """直接用同一个 tmp 库写入测试数据 (绕过 HTTP)。"""
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()
    chatstore.add_memories("c1", ["事实A: mydb 用于电商"], database="mydb")
    chatstore.add_memories("c1", ["事实B: pgdb 用于指标"], database="pgdb")


def test_memories_list_and_q_filter(client, tmp_path):
    _seed_via_store(tmp_path)
    r = client.get("/api/memories?limit=100")
    assert r.status_code == 200
    rows = r.get_json()["memories"]
    assert len(rows) == 2

    r = client.get("/api/memories?q=电商")
    rows = r.get_json()["memories"]
    assert len(rows) == 1 and "mydb" in rows[0]["content"]


def test_memories_delete(client, tmp_path):
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()
    chatstore.add_memories("c1", ["事实X"], database=None)
    rows = chatstore.search_memories(terms=["事实"], limit=5)
    mid = rows[0]["id"]

    assert client.delete(f"/api/memories/{mid}").status_code == 200
    assert client.delete(f"/api/memories/{mid}").status_code == 404
    assert client.get("/api/memories").get_json()["total"] == 0


def test_memories_clear(client, tmp_path):
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()
    chatstore.add_memories("c1", ["事实1"], database=None)
    chatstore.add_memories("c1", ["事实2"], database=None)

    r = client.post("/api/memories/clear", json={"conn_id": "c1"})
    assert r.status_code == 200
    assert r.get_json()["deleted"] == 2
    assert client.get("/api/memories").get_json()["total"] == 0


def test_memories_unknown_delete_404(client):
    assert client.delete("/api/memories/999999").status_code == 404


def test_audit_api_entries_and_export(client, tmp_path):
    audit_mod.set_resolver(lambda: tmp_path / "audit.db")
    audit_mod.init()
    client.post(
        "/api/connections", json={"name": "c1", "db_type": "mysql", "host": "h", "port": 3306}
    )
    r = client.get("/api/audit?action=connection")
    assert r.status_code == 200
    body = r.get_json()
    assert body["total"] >= 1
    assert body["entries"][0]["action"] == "connection.upsert"

    csv_resp = client.get("/api/audit/export")
    assert csv_resp.status_code == 200
    assert "connection.upsert" in csv_resp.get_data(as_text=True)
