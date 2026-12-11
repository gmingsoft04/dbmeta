"""单元测试：MySQL 适配器 SQL 的保留字/占位符约束

回归背景: `table_rows AS rows` 在 MySQL 8 直接语法报错 (1064), 因为 ROWS 是保留字 ——
而 PG 适配器同样写法没事, 所以本地 PG 测试永远发现不了。
"""

import re

import pytest

from dbmeta.adapters.mysql import MySQLAdapter

pytestmark = pytest.mark.unit

# MySQL 8 保留字里容易撞上的列别名
RESERVED_ALIASES = ("rows", "tables", "key", "rank", "system", "interval", "usage")


def _all_sql():
    a = MySQLAdapter()
    yield "list_databases_sql", a.list_databases_sql()[0]
    yield "list_tables_sql", a.list_tables_sql("db", 5)[0]
    yield "table_info_sql", a.table_info_sql("db", "t")[0]
    yield "time_columns_sql", a.time_columns_sql("db", "t")[0]
    yield "max_value_sql", a.max_value_sql("db", "t", "c")[0]
    yield "sample_rows_sql", a.sample_rows_sql("t", 5)[0]
    yield "columns_sql", a.columns_sql("db", "t")[0]
    yield "indexes_sql", a.indexes_sql("db", "t")[0]
    yield "stale_tables_sql", a.stale_tables_sql("db")[0]


class TestReservedWordAliases:
    def test_no_bare_reserved_alias(self):
        for label, sql in _all_sql():
            for word in RESERVED_ALIASES:
                # 匹配 "AS rows" 这种没有被反引号包起来的别名
                bare = re.findall(rf"\bAS\s+{word}\b(?!`)", sql, flags=re.IGNORECASE)
                assert not bare, f"{label}: 别名 {word} 是 MySQL 保留字, 必须加反引号 ({sql!r})"

    def test_list_tables_keeps_expected_aliases(self):
        sql = MySQLAdapter().list_tables_sql("db", 5)[0]
        for alias in ("name", "rows", "data_length", "index_length", "engine", "update_time"):
            assert alias in sql


class TestParameterization:
    """所有带参数查询必须用 %s 占位 (SQL 注入防护), 不能拼接标识符以外的值"""

    def test_placeholders_present(self):
        a = MySQLAdapter()
        assert "%s" in a.list_tables_sql("db", 5)[0]
        assert "%s" in a.table_info_sql("db", "t")[0]
        assert "%s" in a.columns_sql("db", "t")[0]

    def test_identifiers_are_backticked(self):
        a = MySQLAdapter()
        assert a.max_value_sql("db", "t", "created_at")[0].count("`") == 4
        assert a.sample_rows_sql("t", 5)[0].startswith("SELECT * FROM `t`")

    def test_identifier_rejects_injection(self):
        a = MySQLAdapter()
        with pytest.raises(ValueError):
            a.max_value_sql("db", "t", "c); DROP TABLE x; --")


class TestConnectionParams:
    """connect() 必须从 MYSQL_* 环境变量读参数 (Jenkins Deploy 注入的就是这些)"""

    @staticmethod
    def _capture(monkeypatch):
        import dbmeta.adapters.mysql as mysql_mod

        captured = {}

        def fake_connect(**kwargs):
            captured.update(kwargs)
            return object()

        monkeypatch.setattr(mysql_mod.pymysql, "connect", fake_connect)
        return captured

    def test_env_defaults(self, monkeypatch):
        for k in ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_USER", "MYSQL_PASSWORD"):
            monkeypatch.delenv(k, raising=False)
        captured = self._capture(monkeypatch)
        MySQLAdapter().connect()
        assert captured["host"] == "localhost"
        assert captured["port"] == 3306
        assert captured["user"] == "root"

    def test_env_overrides(self, monkeypatch):
        import pymysql

        monkeypatch.setenv("MYSQL_HOST", "192.0.2.137")
        monkeypatch.setenv("MYSQL_PORT", "3336")
        monkeypatch.setenv("MYSQL_USER", "ruoyi")
        monkeypatch.setenv("MYSQL_PASSWORD", "secret")
        captured = self._capture(monkeypatch)
        MySQLAdapter().connect(database="ry_vue")
        assert captured["host"] == "192.0.2.137"
        assert captured["port"] == 3336
        assert captured["user"] == "ruoyi"
        assert captured["password"] == "secret"
        assert captured["database"] == "ry_vue"
        assert captured["cursorclass"] is pymysql.cursors.DictCursor
