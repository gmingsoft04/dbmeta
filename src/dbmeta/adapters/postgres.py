"""
dbmeta.adapters.postgres — PostgreSQL 适配器 (psycopg2 + pg_catalog/pg_stat)

注意 PG 的 SQL 差异:
  - 库 = database (pg_database)
  - schema 概念: 一个 database 下多个 schema, 默认 public
  - 表 = pg_class.relkind='r'
  - 表大小 = pg_total_relation_size(oid)
  - 行数 (估计) = pg_stat_user_tables.n_live_tup 或 pg_class.reltuples
  - update_time 不存在; 用 pg_stat_user_tables.last_analyze / last_autoanalyze / DML stat
    这里简化为: 如果有触发器记录 updated_at, 用它; 否则用 last_analyze 时间
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

import psycopg2
import psycopg2.extras

from dbmeta.adapters.base import BaseAdapter


class PostgresAdapter(BaseAdapter):
    name = "postgres"

    # PG 保留/系统库
    SYSTEM_DBS = ("postgres", "template0", "template1")

    def __init__(self, config: Mapping | None = None):
        # config: 连接管理器的显式连接配置; None = 沿用环境变量 (旧行为)
        self._cfg = dict(config or {})

    def connect(self, database: str | None = None) -> Any:
        # env 兜底链保持与旧版一致: PG_* > MYSQL_* > 默认
        return psycopg2.connect(
            host=self._setting(
                self._cfg, "host", "PG_HOST", os.environ.get("MYSQL_HOST", "localhost")
            ),
            port=int(
                self._setting(self._cfg, "port", "PG_PORT", os.environ.get("MYSQL_PORT", "5432"))
            ),
            user=self._setting(
                self._cfg, "user", "PG_USER", os.environ.get("MYSQL_USER", "postgres")
            ),
            password=self._setting(
                self._cfg,
                "password",
                "PG_PASSWORD",
                os.environ.get("MYSQL_PASSWORD", ""),
            ),
            dbname=database or self._setting(self._cfg, "database", "PG_DATABASE", "postgres"),
            connect_timeout=5,
        )

    def quote_ident(self, name: str) -> str:
        # PG 用双引号
        return f'"{self.check_ident(name)}"'

    # ===== 业务库列表 =====
    # PG 跨库查询需要 pg_database + 对每个 db 单独连接查 schema/tables.
    # 这里返回 (sql, args) 不行 — 需要逻辑循环. 改: 上层 list_databases 检测到 PG 时
    # 调 list_databases_pg() 这种"自带多连接"的方法.
    # 简化: 上层 (tools.list_databases) 调 a.list_databases_pg() 替代 list_databases_sql().
    def list_databases_pg(self) -> list[dict]:
        """列出业务库的容量/表数 (PG 实现: 需要逐库连接)"""
        # 1) 拿所有非模板库
        conn = self.connect()
        cur = conn.cursor()
        cur.execute(
            "SELECT datname FROM pg_database WHERE datistemplate=false AND datname NOT IN ('postgres','template0','template1')"
        )
        db_names = [r[0] for r in cur.fetchall()]
        conn.close()

        out = []
        for db in db_names:
            try:
                # 2) 对每个库单独连接
                c2 = self.connect(db)
                cur2 = c2.cursor()
                cur2.execute(
                    """
                    SELECT
                        COUNT(*) AS cnt,
                        COALESCE(SUM(pg_total_relation_size(c.oid)), 0)::bigint AS size_bytes,
                        MAX(st.last_analyze) AS last_update
                    FROM pg_namespace n
                    JOIN pg_class c ON c.relnamespace = n.oid AND c.relkind = 'r'
                    LEFT JOIN pg_stat_user_tables st
                        ON st.schemaname = n.nspname AND st.relname = c.relname
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                """
                )
                r = cur2.fetchone()
                c2.close()
                out.append(
                    {
                        "name": db,
                        "tables": r[0] or 0,
                        "size_bytes": r[1] or 0,
                        "last_update": r[2],
                    }
                )
            except Exception:
                out.append({"name": db, "tables": 0, "size_bytes": 0, "last_update": None})
        # 排序
        out.sort(key=lambda x: x["size_bytes"], reverse=True)
        return out

    def list_databases_sql(self) -> tuple[str, tuple]:
        # PG 不支持跨库 query 业务库容量 (只能 list_databases_pg 自定义)
        # 这里返回空 SQL 让上层检测, 实际由 list_databases() 用 list_databases_pg() 替代
        return ("SELECT 1", ())

    # ===== 单库表清单 =====
    # PG 里 `database` 指 database, 默认扫 public schema
    # 想要其他 schema: 改 future 传 schema 参数 (TODO)
    def list_tables_sql(self, database: str, limit: int) -> tuple[str, tuple]:
        return (
            """
            SELECT
                c.relname AS name,
                COALESCE(st.n_live_tup, c.reltuples::bigint) AS rows,
                pg_relation_size(c.oid) AS data_length,
                pg_indexes_size(c.oid) AS index_length,
                'PG' AS engine,
                obj_description(c.oid, 'pg_class') AS table_comment,
                st.last_analyze AS update_time,
                NULL AS create_time
            FROM pg_namespace n
            JOIN pg_class c ON c.relnamespace = n.oid
            LEFT JOIN pg_stat_user_tables st
                ON st.schemaname = n.nspname AND st.relname = c.relname
            WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
              AND c.relkind = 'r'
              AND n.nspname = 'public'
            ORDER BY (pg_relation_size(c.oid) + pg_indexes_size(c.oid)) DESC
            LIMIT %s
        """,
            (limit,),
        )

    def table_info_sql(self, database: str, table: str) -> tuple[str, tuple]:
        return (
            """
            SELECT
                st.last_analyze AS update_time,
                NULL AS create_time,
                COALESCE(st.n_live_tup, c.reltuples::bigint) AS table_rows
            FROM pg_namespace n
            JOIN pg_class c ON c.relnamespace = n.oid
            LEFT JOIN pg_stat_user_tables st
                ON st.schemaname = n.nspname AND st.relname = c.relname
            WHERE n.nspname = 'public'
              AND c.relkind = 'r'
              AND c.relname = %s
        """,
            (table,),
        )

    def time_columns_sql(self, database: str, table: str) -> tuple[str, tuple]:
        return (
            """
            SELECT a.attname AS column_name, format_type(a.atttypid, a.atttypmod) AS data_type
            FROM pg_namespace n
            JOIN pg_class c ON c.relnamespace = n.oid
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            JOIN pg_type t ON t.oid = a.atttypid
            WHERE n.nspname = 'public' AND c.relname = %s
              AND t.typname IN ('timestamp', 'timestamptz', 'datetime')
            ORDER BY a.attnum
            LIMIT 3
        """,
            (table,),
        )

    def max_value_sql(self, database: str, table: str, column: str) -> tuple[str, tuple]:
        return (
            f"SELECT MAX({self.quote_ident(column)}) AS mx FROM public.{self.quote_ident(table)}",
            (),
        )

    def sample_rows_sql(self, table: str, limit: int) -> tuple[str, tuple]:
        # 默认 public schema (PG 默认)
        return f"SELECT * FROM public.{self.quote_ident(table)} LIMIT %s", (limit,)

    def columns_sql(self, database: str, table: str) -> tuple[str, tuple]:
        return (
            """
            SELECT
                a.attname AS column_name,
                format_type(a.atttypid, a.atttypmod) AS column_type,
                NOT a.attnotnull AS is_nullable,
                CASE WHEN i.indisprimary THEN 'PRI' ELSE '' END AS column_key,
                col_description(c.oid, a.attnum) AS column_comment
            FROM pg_namespace n
            JOIN pg_class c ON c.relnamespace = n.oid
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            LEFT JOIN pg_index i ON i.indrelid = c.oid AND a.attnum = ANY(i.indkey) AND i.indisprimary
            WHERE n.nspname = 'public' AND c.relname = %s
            ORDER BY a.attnum
        """,
            (table,),
        )

    def indexes_sql(self, database: str, table: str) -> tuple[str, tuple]:
        # 注意: pg_index 与 pg_class 必须用不同别名 —— 两者同用 i 会
        # 触发 PG "table name i specified more than once", 而调用方吞掉异常后
        # 表现为"该表没有索引" (线上 PG 的 card 表 PK 索引因此消失)
        return (
            """
            SELECT
                ix.relname AS index_name,
                (
                    SELECT string_agg(a.attname, ',' ORDER BY array_position(i.indkey, a.attnum))
                    FROM pg_attribute a
                    WHERE a.attrelid = t.oid AND a.attnum = ANY(i.indkey)
                ) AS cols,
                NOT i.indisunique AS non_unique
            FROM pg_index i
            JOIN pg_class t ON t.oid = i.indrelid
            JOIN pg_class ix ON ix.oid = i.indexrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE n.nspname = 'public' AND t.relname = %s
        """,
            (table,),
        )

    def stale_tables_sql(self, database: str) -> tuple[str, tuple]:
        return (
            """
            SELECT
                c.relname AS table_name,
                COALESCE(st.n_live_tup, c.reltuples::bigint) AS table_rows,
                st.last_analyze AS update_time,
                NULL AS create_time,
                (pg_relation_size(c.oid) + pg_indexes_size(c.oid)) AS size_bytes
            FROM pg_namespace n
            JOIN pg_class c ON c.relnamespace = n.oid
            LEFT JOIN pg_stat_user_tables st
                ON st.schemaname = n.nspname AND st.relname = c.relname
            WHERE n.nspname = 'public'
              AND c.relkind = 'r'
            ORDER BY st.last_analyze ASC NULLS FIRST
        """,
            (),
        )

    def health_check(self) -> dict:
        try:
            conn = self.connect()
            cur = conn.cursor()
            cur.execute("SELECT version()")
            row = cur.fetchone()
            conn.close()
            version_str = row[0] if row else "?"
            # "PostgreSQL 12.12 ..." → "12.12"
            ver = version_str.split()[1] if len(version_str.split()) > 1 else "?"
            return {
                "ok": True,
                "version": ver,
                "full_version": version_str,
                "host": os.environ.get("PG_HOST", "localhost"),
                "port": int(os.environ.get("PG_PORT", "5432")),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)[:120]}
