"""
dbmeta.tools — 4 个只读数据库体检工具 (通过 adapter 分发, 支持 MySQL/PostgreSQL)

API 设计: 每个函数返回 dict (不是 ORM 对象), 便于:
  - 直接喂给 LLM (JSON 可序列化)
  - 终端 print 友好
  - Web API 返回 JSON
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

# 允许作为脚本直接运行 (python tools.py)
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from dbmeta.adapters import get_adapter

# 兼容旧 API: 重新导出 check_ident (上层用)
check_ident = get_adapter().__class__.check_ident
__all__ = [
    "check_ident",
    "human_size",
    "stale_days",
    "list_databases",
    "list_tables",
    "table_detail",
    "find_stale_tables",
]


# ===== 共用: 数值安全转 int =====
# MySQL 的 SUM()/COUNT() 走 DECIMAL, pymysql 返回 Decimal → Flask jsonify 会
# 把它序列化成 JSON 字符串 ("2080768"), 破坏 size_bytes/tables 的数值类型。
def _num(value) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


# ===== 共用: 人类可读字节 =====
def human_size(num_bytes) -> str:
    if num_bytes is None:
        return "未知"
    try:
        n = float(num_bytes)
    except (TypeError, ValueError):
        return "未知"
    if n < 1024:
        return f"{n:.0f} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    return f"{n / 1024 / 1024 / 1024:.1f} GB"


# ===== 共用: 新鲜度天数 =====
def stale_days(update_time, now: datetime | None = None) -> int | None:
    """距离上次更新的天数 (update_time 为空返回 None)"""
    if not update_time:
        return None
    if isinstance(update_time, str):
        try:
            update_time = datetime.fromisoformat(update_time)
        except ValueError:
            return None
    if now is None:
        now = datetime.now()
    return (now - update_time).days


# ===== 4 个工具实现 (调 adapter) =====


def list_databases(db_type: str | None = None, adapter=None) -> dict:
    """实例内所有业务库的容量/表数量概览 (排除系统库)"""
    a = adapter or get_adapter(db_type)
    # PG 需要跨库连接, 走专属方法
    if a.name == "postgres":
        rows = a.list_databases_pg()
    else:
        sql, args = a.list_databases_sql()
        rows = a.fetchall(sql, args)
    system = getattr(a, "SYSTEM_DBS", ())
    out = []
    for r in rows:
        if r["name"] in system:
            continue
        size_bytes = _num(r["size_bytes"])
        out.append(
            {
                "database": r["name"],
                "tables": _num(r["tables"]),
                "size": human_size(size_bytes),
                "size_bytes": size_bytes,
                "last_update": str(r["last_update"]) if r["last_update"] else "未知",
            }
        )
    return {"databases": out, "db_type": a.name}


def list_tables(database: str, limit: int = 50, db_type: str | None = None, adapter=None) -> dict:
    """某库表清单 (按 size desc)"""
    a = adapter or get_adapter(db_type)
    db = check_ident(database)
    limit = max(1, min(int(limit), 200))
    sql, args = a.list_tables_sql(db, limit)
    # PG 必须连到目标库: public schema 是"库内"概念, 连错库会返回 0 表 (MySQL 忽略该参数)
    rows = a.fetchall(sql, args, database=db)
    tables = []
    total_bytes = 0
    for r in rows:
        sz = _num(r["data_length"]) + _num(r["index_length"])
        total_bytes += sz
        tables.append(
            {
                "name": r["name"],
                "rows": _num(r["rows"]),
                "size": human_size(sz),
                "size_bytes": sz,
                "engine": r["engine"] or "?",
                "comment": (r["table_comment"] or "")[:40],
                "updated_at": str(r["update_time"]) if r["update_time"] else "未知",
                "stale_days": stale_days(r["update_time"]),
            }
        )
    return {
        "database": db,
        "tables": tables,
        "returned": len(tables),
        "total_size": human_size(total_bytes),
        "db_type": a.name,
    }


def table_detail(
    database: str,
    table: str,
    sample: int = 3,
    db_type: str | None = None,
    adapter=None,
) -> dict:
    """表结构 + 索引 + 样本行"""
    a = adapter or get_adapter(db_type)
    db = check_ident(database)
    tb = check_ident(table)
    sample = max(1, min(int(sample), 10))

    # 元信息
    sql_info, args_info = a.table_info_sql(db, tb)
    info_rows = a.fetchall(sql_info, args_info, database=db)
    if not info_rows:
        return {"error": f"表不存在: {db}.{tb}", "db_type": a.name}
    info = info_rows[0]

    # 新鲜度: 如果 update_time 为空, 找 datetime 列取 MAX
    candidates = []
    sql_time, args_time = a.time_columns_sql(db, tb)
    time_cols = a.fetchall(sql_time, args_time, database=db)
    for col in time_cols:
        col_name = col["column_name"]
        try:
            sql_max, args_max = a.max_value_sql(db, tb, col_name)
            r = a.fetchall(sql_max, args_max, database=db)
            if r and r[0]["mx"]:
                candidates.append(
                    {
                        "column": col_name,
                        "max_value": str(r[0]["mx"]),
                        "days_ago": stale_days(r[0]["mx"]),
                    }
                )
        except Exception:
            continue
    candidates.sort(key=lambda x: x["max_value"], reverse=True)

    # 列
    sql_cols, args_cols = a.columns_sql(db, tb)
    col_rows = a.fetchall(sql_cols, args_cols, database=db)
    columns = [
        {
            "name": c["column_name"],
            "type": c["column_type"],
            "nullable": c["is_nullable"] in ("YES", True),
            "key": c["column_key"] or "",
            "comment": (c["column_comment"] or "")[:40],
        }
        for c in col_rows
    ]

    # 索引
    try:
        sql_idx, args_idx = a.indexes_sql(db, tb)
        idx_rows = a.fetchall(sql_idx, args_idx, database=db)
        indexes = [
            {
                "name": r["index_name"],
                "columns": (r["cols"] or "").split(",") if r["cols"] else [],
                "unique": not r["non_unique"],
            }
            for r in idx_rows
        ]
    except Exception:
        indexes = []

    # 采样
    try:
        sql_smp, args_smp = a.sample_rows_sql(tb, sample)
        samples = a.fetchall(sql_smp, args_smp, database=db)
        samples = [
            {k: (str(v)[:50] if v is not None else None) for k, v in row.items()} for row in samples
        ]
    except Exception as e:
        samples = [{"error": str(e)[:80]}]

    return {
        "database": db,
        "table": tb,
        "schema_update_time": str(info["update_time"]) if info["update_time"] else None,
        "table_rows_est": _num(info["table_rows"]),
        "freshest_candidates": candidates[:3],
        "note": "update_time 为 NULL 时, 用 datetime 列的 MAX 时间作为真实新鲜度参考",
        "columns": columns,
        "indexes": indexes,
        "sample_rows": samples,
        "db_type": a.name,
    }


def find_stale_tables(
    database: str, days: int = 30, db_type: str | None = None, adapter=None
) -> dict:
    """找出超过 N 天未更新的表 (update_time IS NULL 的表, 另行确认)"""
    a = adapter or get_adapter(db_type)
    db = check_ident(database)
    days = max(1, int(days))
    sql, args = a.stale_tables_sql(db)
    rows = a.fetchall(sql, args, database=db)
    stale, unknown, fresh = [], [], []
    for r in rows:
        item = {
            "table": r["table_name"],
            "rows": _num(r["table_rows"]),
            "size": human_size(r["size_bytes"]),
            "updated_at": str(r["update_time"]) if r["update_time"] else None,
            "stale_days": stale_days(r["update_time"]),
        }
        if r["update_time"] is None:
            unknown.append(item)
        else:
            d = item["stale_days"] or 0
            (stale if d > days else fresh).append(item)
    return {
        "database": db,
        "threshold_days": days,
        "stale_tables": sorted(stale, key=lambda x: x["stale_days"] or 0, reverse=True),
        "unknown_update_time": unknown,
        "fresh_count": len(fresh),
        "db_type": a.name,
    }
