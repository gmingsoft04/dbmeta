"""
dbmeta.adapters.base — Adapter 抽象接口

所有方法返回 list[dict] 或 dict（与原 tools.py API 一致），
这样上层 (tools.py / pipeline.py / cli.py) 不感知具体 DB 类型。
"""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any


class BaseAdapter(ABC):
    """数据库适配器抽象基类"""

    # 适配器标识 (子类覆盖)
    name: str = "base"

    @abstractmethod
    def connect(self, database: str | None = None) -> Any:
        """返回已打开的连接对象 (调用方负责 close)"""

    @abstractmethod
    def list_databases_sql(self) -> tuple[str, tuple]:
        """列出所有业务库 (排除系统库) 的 (SQL, args)
        Note: PG 不支持跨库 query, 子类用 list_databases_pg() 替代
        """

    def list_databases_pg(self) -> list[dict]:
        """PG 专属: 跨库列表. 默认 fallback 到 list_databases_sql()."""
        sql, args = self.list_databases_sql()
        rows = self.fetchall(sql, args)
        return [dict(r) for r in rows]

    @abstractmethod
    def list_tables_sql(self, database: str, limit: int) -> tuple[str, tuple]:
        """某库表清单的 (SQL, args)"""

    @abstractmethod
    def table_info_sql(self, database: str, table: str) -> tuple[str, tuple]:
        """表元信息 (update_time, create_time, table_rows) 的 (SQL, args)"""

    @abstractmethod
    def time_columns_sql(self, database: str, table: str) -> tuple[str, tuple]:
        """找 datetime/timestamp 列名的 (SQL, args)"""

    @abstractmethod
    def max_value_sql(self, database: str, table: str, column: str) -> tuple[str, tuple]:
        """取某列最大值的 (SQL, args)"""

    @abstractmethod
    def sample_rows_sql(self, table: str, limit: int) -> tuple[str, tuple]:
        """采样行 (SQL, args) — 包含 schema 限定"""

    @abstractmethod
    def columns_sql(self, database: str, table: str) -> tuple[str, tuple]:
        """列元信息的 (SQL, args)"""

    @abstractmethod
    def indexes_sql(self, database: str, table: str) -> tuple[str, tuple]:
        """索引元信息的 (SQL, args)"""

    @abstractmethod
    def stale_tables_sql(self, database: str) -> tuple[str, tuple]:
        """查所有表 + update_time 的 (SQL, args)"""

    @abstractmethod
    def quote_ident(self, name: str) -> str:
        """SQL 标识符引用 (反引号 / 双引号)"""

    @abstractmethod
    def health_check(self) -> dict:
        """doctor 命令用的连通性检查 — 返回 {ok, version, ...}"""

    # 共用: 取连接参数 — 显式 config(连接管理器) 优先, 其次环境变量, 最后默认值
    @staticmethod
    def _setting(cfg: Mapping, key: str, env_key: str, default: str = "") -> str:
        v = cfg.get(key)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
        return os.environ.get(env_key, default)

    # 共用: 标识符安全校验 (跟 MySQL 一样: ^[a-zA-Z0-9_]+$ 长度 ≤ 64)
    @staticmethod
    def check_ident(name: str) -> str:
        if not name or not isinstance(name, str):
            raise ValueError(f"非法的标识符: {name!r}")
        if len(name) > 64:
            raise ValueError(f"标识符过长 (>64): {name!r}")
        if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", name):
            raise ValueError(f"非法的标识符 (必须 ^[a-zA-Z_][a-zA-Z0-9_]*$): {name!r}")
        return name

    # 共用: 执行查询 → list[dict]
    # 兼容两种游标: 元组行 (psycopg2 默认) 与 字典行 (pymysql DictCursor)。
    # 注意: 字典行不能再 zip(cols, row) —— 迭代 dict 得到的是 key,
    # 会把每列映射成它自己的列名 (MySQL 线上踩过的坑)。
    def fetchall(self, sql: str, args: tuple = (), database: str | None = None) -> list[dict]:
        conn = self.connect(database)
        try:
            cur = conn.cursor()
            cur.execute(sql, args)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = []
            for r in cur.fetchall():
                if isinstance(r, Mapping):
                    rows.append(dict(r))
                else:
                    rows.append(dict(zip(cols, r, strict=False)))
            return rows
        finally:
            conn.close()


# 延迟 import 避免循环


def get_adapter(db_type: str | None = None, config: Mapping | None = None) -> BaseAdapter:
    """工厂: config (连接管理器的连接配置) 优先, 其次 db_type / DB_TYPE 环境变量。

    config 形如 {"db_type": "mysql", "host": ..., "port": ..., "user": ...,
    "password": ..., "database"(仅 PG 必要)}; 传入后 adapter 全部连接参数来自
    config, 不再读环境变量 → 支持多 MySQL / 多 PostgreSQL 实例。
    """
    if config is not None:
        db_type = config.get("db_type") or db_type
    t = (db_type or os.environ.get("DB_TYPE", "mysql")).lower()
    if t in ("mysql", "mariadb"):
        from dbmeta.adapters.mysql import MySQLAdapter

        return MySQLAdapter(config)
    if t in ("postgres", "postgresql", "pg"):
        from dbmeta.adapters.postgres import PostgresAdapter

        return PostgresAdapter(config)
    raise ValueError(f"不支持的 DB_TYPE: {t!r} (可选: mysql / postgres)")
