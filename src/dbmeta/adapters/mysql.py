"""
dbmeta.adapters.mysql — MySQL/MariaDB 适配器 (pymysql + information_schema)
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

import pymysql

from dbmeta.adapters.base import BaseAdapter


class MySQLAdapter(BaseAdapter):
    name = "mysql"

    SYSTEM_DBS = ("mysql", "sys", "information_schema", "performance_schema")

    def __init__(self, config: Mapping | None = None):
        # config: 连接管理器的显式连接配置; None = 沿用环境变量 (旧行为)
        self._cfg = dict(config or {})

    def connect(self, database: str | None = None) -> Any:
        return pymysql.connect(
            host=self._setting(self._cfg, "host", "MYSQL_HOST", "localhost"),
            port=int(self._setting(self._cfg, "port", "MYSQL_PORT", "3306")),
            user=self._setting(self._cfg, "user", "MYSQL_USER", "root"),
            password=self._setting(self._cfg, "password", "MYSQL_PASSWORD", ""),
            database=database or None,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
        )

    def quote_ident(self, name: str) -> str:
        return f"`{self.check_ident(name)}`"

    def list_databases_sql(self) -> tuple[str, tuple]:
        # 注意: tables 在 MySQL 8 是保留字, 别名加反引号
        return (
            """
            SELECT table_schema AS `name`,
                   COUNT(*) AS `tables`,
                   COALESCE(SUM(data_length + index_length), 0) AS size_bytes,
                   MAX(update_time) AS last_update
            FROM information_schema.tables
            WHERE table_type = 'BASE TABLE'
            GROUP BY table_schema
            ORDER BY size_bytes DESC
        """,
            (),
        )

    def list_tables_sql(self, database: str, limit: int) -> tuple[str, tuple]:
        # 注意: rows / tables 在 MySQL 8 是保留字, 别名必须加反引号
        return (
            """
            SELECT table_name AS `name`, table_rows AS `rows`,
                   data_length AS data_length, index_length AS index_length,
                   engine AS engine, table_comment AS table_comment,
                   update_time AS update_time, create_time AS create_time
            FROM information_schema.tables
            WHERE table_schema = %s AND table_type = 'BASE TABLE'
            ORDER BY (data_length + index_length) DESC
            LIMIT %s
        """,
            (database, limit),
        )

    def table_info_sql(self, database: str, table: str) -> tuple[str, tuple]:
        return (
            """
            SELECT update_time AS update_time, create_time AS create_time, table_rows AS table_rows
            FROM information_schema.tables
            WHERE table_schema = %s AND table_name = %s
        """,
            (database, table),
        )

    def time_columns_sql(self, database: str, table: str) -> tuple[str, tuple]:
        return (
            """
            SELECT column_name AS column_name, data_type AS data_type
            FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s
              AND data_type IN ('datetime', 'timestamp')
            ORDER BY ordinal_position LIMIT 3
        """,
            (database, table),
        )

    def max_value_sql(self, database: str, table: str, column: str) -> tuple[str, tuple]:
        qcol = self.quote_ident(column)
        qtab = self.quote_ident(table)
        return f"SELECT MAX({qcol}) AS mx FROM {qtab}", ()

    def sample_rows_sql(self, table: str, limit: int) -> tuple[str, tuple]:
        return f"SELECT * FROM {self.quote_ident(table)} LIMIT %s", (limit,)

    def columns_sql(self, database: str, table: str) -> tuple[str, tuple]:
        return (
            """
            SELECT column_name AS column_name, column_type AS column_type,
                   is_nullable AS is_nullable, column_key AS column_key,
                   column_comment AS column_comment
            FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s
            ORDER BY ordinal_position
        """,
            (database, table),
        )

    def indexes_sql(self, database: str, table: str) -> tuple[str, tuple]:
        return (
            """
            SELECT index_name AS index_name,
                   GROUP_CONCAT(column_name ORDER BY seq_in_index) AS cols,
                   MAX(non_unique) AS non_unique
            FROM information_schema.statistics
            WHERE table_schema = %s AND table_name = %s
            GROUP BY index_name
        """,
            (database, table),
        )

    def stale_tables_sql(self, database: str) -> tuple[str, tuple]:
        return (
            """
            SELECT table_name AS table_name, table_rows AS table_rows,
                   update_time AS update_time, create_time AS create_time,
                   data_length + index_length AS size_bytes
            FROM information_schema.tables
            WHERE table_schema = %s AND table_type = 'BASE TABLE'
            ORDER BY update_time ASC
        """,
            (database,),
        )

    def health_check(self) -> dict:
        try:
            conn = self.connect()
            cur = conn.cursor()
            cur.execute("SELECT VERSION() AS version")
            row = cur.fetchone()
            conn.close()
            return {
                "ok": True,
                "version": row["version"] if row else "?",
                "host": os.environ.get("MYSQL_HOST", "localhost"),
                "port": int(os.environ.get("MYSQL_PORT", "3306")),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)[:120]}
