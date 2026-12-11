"""集成测试: tools 真实 MySQL + PostgreSQL 探活 (连你的本地)

依赖:
- MySQL 8 @ localhost:3336 (root/12345678, 有 agent_base 库 + web_tasks 表)
- PostgreSQL 12 @ localhost:5432 (postgres/12345678, 有 testdb 库 + public.student 表)

如果哪个不可达, 自动 skip 那一组 (不影响其他).
"""

import os
import socket

import pytest

pytestmark = pytest.mark.integration


# ===== MySQL =====
def _mysql_reachable() -> bool:
    """真的连上 + 认证成功才跑"""
    if not os.environ.get("MYSQL_PASSWORD"):
        return False
    try:
        import pymysql

        conn = pymysql.connect(
            host=os.environ.get("MYSQL_HOST", "localhost"),
            port=int(os.environ.get("MYSQL_PORT", "3336")),
            user=os.environ.get("MYSQL_USER", "root"),
            password=os.environ["MYSQL_PASSWORD"],
            connect_timeout=2,
        )
        conn.close()
        return True
    except Exception:
        return False


mysql_skip = pytest.mark.skipif(not _mysql_reachable(), reason="MySQL 不可达或未配置, 跳过")


@mysql_skip
def test_list_databases_includes_agent_base():
    from dbmeta.tools import list_databases

    out = list_databases()
    names = [d["database"] for d in out["databases"]]
    assert "agent_base" in names
    assert "information_schema" not in names
    assert out["db_type"] == "mysql"


@mysql_skip
def test_table_detail_shape():
    from dbmeta.tools import table_detail

    out = table_detail("agent_base", "web_tasks", sample=2)
    assert out["database"] == "agent_base"
    cols = [c["name"] for c in out["columns"]]
    assert "task_id" in cols
    assert "freshness" in out
    assert out["db_type"] == "mysql"


@mysql_skip
def test_find_stale_tables_shape():
    from dbmeta.tools import find_stale_tables

    out = find_stale_tables("agent_base", days=30)
    assert out["threshold_days"] == 30
    assert "stale_tables" in out
    assert "unknown_update_time" in out


# ===== PostgreSQL =====
def _pg_reachable() -> bool:
    """真的连上 + 认证成功才跑"""
    if not os.environ.get("PG_PASSWORD"):
        return False
    try:
        import psycopg2

        conn = psycopg2.connect(
            host=os.environ.get("PG_HOST", "localhost"),
            port=int(os.environ.get("PG_PORT", "5432")),
            user=os.environ.get("PG_USER", "postgres"),
            password=os.environ["PG_PASSWORD"],
            connect_timeout=2,
        )
        conn.close()
        return True
    except Exception:
        return False


pg_skip = pytest.mark.skipif(not _pg_reachable(), reason="PostgreSQL 不可达或未配置, 跳过")


@pg_skip
def test_pg_list_databases_includes_testdb():
    from dbmeta.tools import list_databases

    out = list_databases(db_type="postgres")
    names = [d["database"] for d in out["databases"]]
    assert "testdb" in names
    assert "postgres" not in names  # 系统库被排除
    assert out["db_type"] == "postgres"


@pg_skip
def test_pg_list_tables_testdb():
    from dbmeta.tools import list_tables

    out = list_tables("testdb", limit=50, db_type="postgres")
    assert out["database"] == "testdb"
    assert out["returned"] > 0
    # testdb 的 public schema 应至少有 student 表
    names = [t["name"] for t in out["tables"]]
    assert "student" in names


@pg_skip
def test_pg_table_detail_shape():
    from dbmeta.tools import table_detail

    out = table_detail("testdb", "student", sample=2, db_type="postgres")
    assert out["database"] == "testdb"
    assert out["table"] == "student"
    cols = [c["name"] for c in out["columns"]]
    # student 表预期有 id, name 列
    assert "id" in cols
    assert out["db_type"] == "postgres"


@pg_skip
def test_pg_find_stale_tables_shape():
    from dbmeta.tools import find_stale_tables

    out = find_stale_tables("testdb", days=30, db_type="postgres")
    assert out["threshold_days"] == 30
    assert "stale_tables" in out
    assert "unknown_update_time" in out
    assert out["db_type"] == "postgres"


@pg_skip
def test_pg_adapter_health_check():
    """PG adapter.health_check() 返 ok=True + version"""
    from dbmeta.adapters import get_adapter

    a = get_adapter("postgres")
    h = a.health_check()
    assert h["ok"] is True
    assert "version" in h
    assert h["port"] == 5432
