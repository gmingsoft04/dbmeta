"""回归: PG 适配器的 SQL 文本约束.

真实起因: indexes_sql 里 `FROM pg_index i ... JOIN pg_class i` 两个表用了同一个别名 i,
PG 直接报 "table name i specified more than once". 但 table_detail 把索引查询包在
try/except 里静默降级为 [], 于是线上表现是"这张表没有索引" (planka.card 的主键索引消失),
既不报错也不进日志 —— 本地 PG 12 能连, 但从没人在 PG 上跑过 table_detail, 所以测不出.
"""

import re

import pytest

from dbmeta.adapters.postgres import PostgresAdapter

pytestmark = pytest.mark.unit

ALIAS_RE = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_][\w.]*)\s+(?:AS\s+)?([A-Za-z_]\w*)")


def _sqls() -> dict[str, str]:
    a = PostgresAdapter()
    pairs = {
        "list_databases_sql": a.list_databases_sql(),
        "list_tables_sql": a.list_tables_sql("ops_agent", 10),
        "table_info_sql": a.table_info_sql("ops_agent", "checkpoints"),
        "columns_sql": a.columns_sql("ops_agent", "checkpoints"),
        "indexes_sql": a.indexes_sql("ops_agent", "checkpoints"),
        "stale_tables_sql": a.stale_tables_sql("ops_agent"),
        "time_columns_sql": a.time_columns_sql("ops_agent", "checkpoints"),
        "sample_rows_sql": a.sample_rows_sql("checkpoints", 3),
        "max_value_sql": a.max_value_sql("ops_agent", "checkpoints", "created_at"),
    }
    return {k: v[0] for k, v in pairs.items()}


class TestNoDuplicateTableAlias:
    """同一查询里一个别名只能绑定一张表 (PG 会直接报错)."""

    def test_all_pg_sql(self):
        bad = {}
        for name, sql in _sqls().items():
            aliases = [m.group(2) for m in ALIAS_RE.finditer(sql)]
            dupes = sorted({x for x in aliases if aliases.count(x) > 1})
            if dupes:
                bad[name] = dupes
        assert not bad, f"SQL 里存在重复的表别名, PG 会报错: {bad}"

    def test_index_name_comes_from_pg_class(self):
        """index_name 必须取自 pg_class (indexrelid), 不能是 pg_index 自己的列."""
        sql = _sqls()["indexes_sql"]
        m = re.search(r"(\w+)\.relname\s+AS\s+index_name", sql)
        assert m, "indexes_sql 未选出 index_name"
        alias = m.group(1)
        owner = re.search(rf"\b(?:FROM|JOIN)\s+([\w.]+)\s+{alias}\b", sql)
        assert owner and owner.group(1) == "pg_class", (
            f"{alias}.relname 应绑定 pg_class, 实际是 {owner and owner.group(1)}"
        )

    def test_public_schema_qualified(self):
        for name in ("list_tables_sql", "columns_sql", "indexes_sql", "stale_tables_sql"):
            assert "public" in _sqls()[name], f"{name} 未限制 schema"


class TestConnectTargetsRequestedDatabase:
    """PG 的 schema 是库内概念: 必须能连到调用方指定的库."""

    def _capture(self, monkeypatch):
        import dbmeta.adapters.postgres as pg_mod

        seen = {}

        def fake_connect(**kw):
            seen.update(kw)
            raise RuntimeError("stop")

        monkeypatch.setattr(pg_mod.psycopg2, "connect", fake_connect)
        return seen

    def test_explicit_database_wins(self, monkeypatch):
        seen = self._capture(monkeypatch)
        monkeypatch.setenv("PG_DATABASE", "postgres")
        with pytest.raises(RuntimeError):
            PostgresAdapter().connect("ops_agent")
        assert seen["dbname"] == "ops_agent"

    def test_falls_back_to_env_then_postgres(self, monkeypatch):
        seen = self._capture(monkeypatch)
        monkeypatch.setenv("PG_DATABASE", "planka")
        with pytest.raises(RuntimeError):
            PostgresAdapter().connect()
        assert seen["dbname"] == "planka"

    def test_mysql_env_fallback(self, monkeypatch):
        import dbmeta.adapters.postgres as pg_mod

        seen = {}

        def fake_connect(**kw):
            seen.update(kw)
            raise RuntimeError("stop")

        monkeypatch.setattr(pg_mod.psycopg2, "connect", fake_connect)
        for k in ("PG_HOST", "PG_PORT", "PG_USER", "PG_PASSWORD", "PG_DATABASE"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("MYSQL_HOST", "192.0.2.137")
        monkeypatch.setenv("MYSQL_PORT", "32639")
        monkeypatch.setenv("MYSQL_USER", "postgres")
        monkeypatch.setenv("MYSQL_PASSWORD", "pw")
        with pytest.raises(RuntimeError):
            PostgresAdapter().connect()
        assert seen["host"] == "192.0.2.137"
        assert seen["port"] == 32639
        assert seen["dbname"] == "postgres"


class TestIdentifierQuoting:
    def test_quotes_identifier(self):
        assert PostgresAdapter().quote_ident("card") == '"card"'

    def test_rejects_injection(self):
        for evil in ("card; drop table x", 'a"b', "a b", ""):
            with pytest.raises(ValueError):
                PostgresAdapter().quote_ident(evil)

    def test_sample_and_max_use_quoted_ident_and_placeholder(self):
        a = PostgresAdapter()
        sql, args = a.sample_rows_sql("card", 3)
        assert '"card"' in sql and sql.rstrip().endswith("LIMIT %s") and args == (3,)
        sql2, args2 = a.max_value_sql("planka", "card", "created_at")
        assert '"created_at"' in sql2 and '"card"' in sql2 and args2 == ()
