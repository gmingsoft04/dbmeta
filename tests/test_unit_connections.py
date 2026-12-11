"""单元测试: 连接管理 (多 MySQL / 多 PostgreSQL)

不需要真实数据库 — 驱动 connect() 用 monkeypatch 截获参数。
"""

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import web  # noqa: E402
from dbmeta.adapters import get_adapter  # noqa: E402
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit

MYSQL_CONN = {
    "name": "生产MySQL",
    "db_type": "mysql",
    "host": "10.0.0.1",
    "port": 3307,
    "user": "app",
    "password": "pw1",
}
PG_CONN = {
    "name": "生产PG",
    "db_type": "postgres",
    "host": "10.0.0.2",
    "port": 5433,
    "user": "pg",
    "password": "pw2",
    "database": "bizdb",
}


@pytest.fixture()
def client(monkeypatch, tmp_path):
    # 隔离: 连接文件跟随 RUNTIME_ENV 写到 tmp; 关闭认证免登录
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    a = create_app()
    a.config.update(TESTING=True)
    return a.test_client()


# ===== CRUD =====


def test_connection_crud_roundtrip(client):
    r = client.post("/api/connections", json=MYSQL_CONN)
    assert r.status_code == 200
    saved = r.get_json()["connection"]
    cid = saved["id"]
    assert saved["host"] == "10.0.0.1"

    conns = client.get("/api/connections").get_json()["connections"]
    assert [c["name"] for c in conns] == ["生产MySQL"]

    # 同名新增拒绝
    r = client.post("/api/connections", json=MYSQL_CONN)
    assert r.status_code == 400
    assert "同名" in r.get_json()["error"]

    # 带 id 更新 (不是新增)
    r = client.post("/api/connections", json={**MYSQL_CONN, "id": cid, "host": "10.0.0.9"})
    assert r.status_code == 200
    conns = client.get("/api/connections").get_json()["connections"]
    assert len(conns) == 1
    assert conns[0]["host"] == "10.0.0.9"

    r = client.delete(f"/api/connections/{cid}")
    assert r.status_code == 200
    assert client.get("/api/connections").get_json()["connections"] == []
    r = client.delete(f"/api/connections/{cid}")
    assert r.status_code == 404


@pytest.mark.parametrize(
    "bad,frag",
    [
        ({**MYSQL_CONN, "name": ""}, "名称"),
        ({**MYSQL_CONN, "host": ""}, "主机"),
        ({**MYSQL_CONN, "db_type": "oracle"}, "db_type"),
        ({**MYSQL_CONN, "port": "abc"}, "端口"),
        ({**MYSQL_CONN, "port": 70000}, "范围"),
    ],
)
def test_connection_validation_400(client, bad, frag):
    r = client.post("/api/connections", json=bad)
    assert r.status_code == 400
    assert frag in r.get_json()["error"]


def test_databases_unknown_conn_400(client):
    r = client.get("/api/databases?conn=nope")
    assert r.status_code == 400
    assert "连接不存在" in r.get_json()["error"]


def test_doctor_unknown_conn_reports_error(client):
    r = client.get("/api/doctor?conn=nope")
    assert r.status_code == 200
    assert "连接不存在" in r.get_json()["db_error"]


def test_connection_test_endpoint_bad_type(client):
    r = client.post("/api/connections/test", json={**MYSQL_CONN, "db_type": "oracle"})
    assert r.status_code == 400


# ===== 适配器: config 注入 > 环境变量 > 默认值 =====


def _capture_connect(monkeypatch, target):
    captured = {}

    def fake_connect(**kw):
        captured.update(kw)
        return object()

    monkeypatch.setattr(target, fake_connect)
    return captured


def test_mysql_adapter_uses_config(monkeypatch):
    cap = _capture_connect(monkeypatch, "dbmeta.adapters.mysql.pymysql.connect")
    monkeypatch.setenv("MYSQL_HOST", "from-env")
    a = get_adapter(config={**MYSQL_CONN, "db_type": "mysql"})
    a.connect("mydb")
    assert cap["host"] == "10.0.0.1"  # config 优先, 不读 env
    assert cap["port"] == 3307
    assert cap["user"] == "app"
    assert cap["password"] == "pw1"
    assert cap["database"] == "mydb"


def test_pg_adapter_uses_config(monkeypatch):
    cap = _capture_connect(monkeypatch, "dbmeta.adapters.postgres.psycopg2.connect")
    a = get_adapter(config=dict(PG_CONN))
    a.connect(None)
    assert cap["host"] == "10.0.0.2"
    assert cap["port"] == 5433
    assert cap["user"] == "pg"
    assert cap["dbname"] == "bizdb"  # PG 的默认连接库来自 config.database


def test_adapter_without_config_still_reads_env(monkeypatch):
    cap = _capture_connect(monkeypatch, "dbmeta.adapters.mysql.pymysql.connect")
    monkeypatch.setenv("MYSQL_HOST", "legacy-host")
    a = get_adapter("mysql")
    a.connect()
    assert cap["host"] == "legacy-host"  # 旧行为 (环境变量) 不受影响


def test_get_adapter_rejects_unknown_type_in_config():
    with pytest.raises(ValueError):
        get_adapter(config={"db_type": "oracle", "host": "x"})


# ===== 报告头连接标记 =====


def test_report_header_connection_and_extraction(tmp_path):
    from dbmeta.pipeline import OrchestratorResult, write_report

    result = OrchestratorResult(strategy="parallel", final="ok")
    fp = write_report(result, "bizdb", tmp_path, connection="生产MySQL")
    text = fp.read_text(encoding="utf-8")
    assert "**连接**: 生产MySQL" in text
    assert web._report_connection(fp) == "生产MySQL"

    # 无连接 (旧行为) 不写标记
    fp2 = write_report(result, "bizdb", tmp_path)
    assert "连接" not in fp2.read_text(encoding="utf-8")
    assert web._report_connection(fp2) == ""
    assert web._report_connection(tmp_path / "nope.md") == ""
