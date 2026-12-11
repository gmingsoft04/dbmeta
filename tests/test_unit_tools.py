"""单元测试：tools.py 纯函数 + 标识符校验"""

import os

import pytest

pytestmark = pytest.mark.unit

# tools 是无 ORM 依赖的纯 pymysql；纯函数可单测
from dbmeta.tools import check_ident, human_size, stale_days


class TestHumanSize:
    def test_bytes(self):
        assert human_size(500) == "500 B"

    def test_kb_mb_gb(self):
        assert human_size(1024) == "1.0 KB"
        assert human_size(1024 * 1024) == "1.0 MB"
        assert human_size(1536 * 1024 * 1024) == "1.5 GB"

    def test_zero_and_none(self):
        assert human_size(0) == "0 B"
        # None/garbage -> "未知" (无法转 float 时显式标 unknown)
        assert human_size(None) == "未知"

    def test_garbage(self):
        assert human_size("abc") == "未知"


class TestStaleDays:
    def test_recent(self):
        from datetime import datetime, timedelta

        now = datetime(2026, 10, 14, 12, 0, 0)
        assert stale_days(now - timedelta(days=3), now=now) == 3

    def test_none_returns_none(self):
        assert stale_days(None) is None

    def test_string_input_parsed(self):
        from datetime import datetime

        now = datetime(2026, 10, 14)
        assert stale_days("2026-10-10 00:00:00", now=now) == 4

    def test_bad_string_returns_none(self):
        assert stale_days("不是日期") is None


class TestCheckIdent:
    def test_valid(self):
        assert check_ident("web_tasks") == "web_tasks"
        assert check_ident("Reports123") == "Reports123"

    @pytest.mark.parametrize("evil", ["", "a; drop table x", "a b", "a-b", "a' OR '1'='1", None])
    def test_invalid_raises(self, evil):
        with pytest.raises(ValueError):
            check_ident(evil)


class TestNum:
    """MySQL SUM()/COUNT() 是 DECIMAL → 必须转成 JSON 数值而不是字符串"""

    def test_decimal_and_str(self):
        from decimal import Decimal

        from dbmeta.tools import _num

        assert _num(Decimal("2080768")) == 2080768
        assert isinstance(_num(Decimal("2080768")), int)
        # pymysql 对 DECIMAL 也可能给出字符串
        assert _num("2080768") == 2080768
        assert _num(59) == 59

    def test_none_and_garbage(self):
        from dbmeta.tools import _num

        assert _num(None) == 0
        assert _num("未知") == 0


class TestListDatabasesCoercesTypes:
    """回归: 线上 MySQL 的 SUM() 经过 jsonify 变成字符串, 破坏 API 数值类型"""

    def test_decimal_size_bytes_becomes_int(self, monkeypatch):
        from decimal import Decimal

        import dbmeta.tools as tools

        class FakeAdapter:
            name = "mysql"
            SYSTEM_DBS = ("information_schema", "mysql", "performance_schema", "sys")

            def list_databases_sql(self):
                return ("select 1", ())

            def fetchall(self, sql, args=(), database=None):
                return [
                    {
                        "name": "ry_vue",
                        "tables": Decimal("59"),
                        "size_bytes": Decimal("2080768"),
                        "last_update": None,
                    },
                    {
                        "name": "information_schema",
                        "tables": 0,
                        "size_bytes": 0,
                        "last_update": None,
                    },
                ]

        monkeypatch.setattr(tools, "get_adapter", lambda db_type=None: FakeAdapter())

        out = tools.list_databases()["databases"]
        assert len(out) == 1
        row = out[0]
        assert row["database"] == "ry_vue"
        assert row["tables"] == 59
        assert row["size_bytes"] == 2080768
        assert isinstance(row["size_bytes"], int)
        assert row["size"] == "2.0 MB"
        assert row["last_update"] == "未知"


class TestListTablesConnectsToRequestedDb:
    """回归: list_tables 曾漏传 database= 给 fetchall.

    PG 下 public schema 属于"库内"概念, 连到默认库 (PG_DATABASE) 会扫错库并返回 0 表 —
    线上表现: ops_agent 有 18 张表, 页面却显示空列表 (MySQL 因不区分库连接而侥幸正常).
    """

    def _fake(self, seen):
        class FakeAdapter:
            name = "postgres"

            def list_tables_sql(self, database, limit):
                return ("select 1", (limit,))

            def fetchall(self, sql, args=(), database=None):
                seen.append(database)
                return [
                    {
                        "name": "km_document",
                        "rows": 12,
                        "data_length": 8192,
                        "index_length": 0,
                        "engine": "PG",
                        "table_comment": None,
                        "update_time": None,
                    }
                ]

        return FakeAdapter()

    def test_database_is_forwarded(self, monkeypatch):
        import dbmeta.tools as tools

        seen = []
        monkeypatch.setattr(tools, "get_adapter", lambda db_type=None: self._fake(seen))

        out = tools.list_tables("ops_agent", limit=5)

        assert seen == ["ops_agent"], "fetchall 未收到目标库名, PG 会连错库"
        assert out["database"] == "ops_agent"
        assert out["returned"] == 1
        assert out["tables"][0]["name"] == "km_document"
        assert out["tables"][0]["rows"] == 12
        assert out["db_type"] == "postgres"
