"""
dbmeta.agent_tools — 只读数据库能力 → LLM 可调用工具集

工具:
    list_databases   列出实例内业务库 (容量/表数)
    list_tables      某库表清单 (行数/大小/引擎/注释/新鲜度)
    table_detail     表结构 + 索引 + 样本行
    find_stale_tables 僵尸表 (超过 N 天未更新)
    run_sql          自由只读 SQL (受 sqlguard 保护: 只允许 SELECT/SHOW/EXPLAIN, 自动 LIMIT)

所有工具只读: 连接由 adapter 的显式 config 决定 (多实例), 不写任何数据。
"""

from __future__ import annotations

from typing import Any

from dbmeta import sqlguard
from dbmeta.agent_core.tool_registry import ToolRegistry

# 工具说明 (给 LLM 看)
_DESC = {
    "list_databases": "列出当前实例内所有业务库及其容量/表数量。用于回答『有哪些库/哪个库最大』。",
    "list_tables": "列出指定库的所有表(名称/行数/大小/引擎/注释/更新时间)。用于回答『某库有哪些表/哪些表大』。",
    "table_detail": "查看指定表的字段定义、索引和少量样本行。用于回答『这张表存什么/有没有主键』。",
    "find_stale_tables": "找出超过指定天数未更新的表(僵尸表候选)。用于回答『哪些表很久没动』。",
    "run_sql": "执行一条只读 SQL 查询(仅允许 SELECT/SHOW/EXPLAIN, 自动加 LIMIT 200)。"
    "信息架构类问题(如某表有哪些列、某列有哪些取值)优先用它。",
}


def build_tool_registry(adapter, database: str | None = None) -> ToolRegistry:
    """把只读 DB 能力注册成工具集。adapter 决定连哪个实例。"""
    # 局部导入并改名: 避免与下面的同名闭包互相遮蔽
    from dbmeta.tools import find_stale_tables as _find_stale
    from dbmeta.tools import list_databases as _list_dbs
    from dbmeta.tools import list_tables as _list_tbls
    from dbmeta.tools import table_detail as _tbl_detail

    registry = ToolRegistry()
    default_db = database

    def _list_databases() -> dict:
        """列出当前实例内所有业务库及其容量/表数量。"""
        return _list_dbs(adapter=adapter)

    def _list_tables(database: str) -> dict:
        """列出指定库的所有表(名称/行数/大小/引擎/注释/更新时间)。"""
        return _list_tbls(database, limit=200, adapter=adapter)

    def _table_detail(database: str, table: str) -> dict:
        """查看指定表的字段定义、索引和少量样本行。"""
        return _tbl_detail(database, table, sample=3, adapter=adapter)

    def _find_stale_tables(database: str, days: int = 30) -> dict:
        """找出超过指定天数未更新的表(僵尸表候选)。"""
        return _find_stale(database, days=days, adapter=adapter)

    def _run_sql(sql: str, database: str | None = None) -> dict:
        """执行一条只读 SQL 查询(仅允许 SELECT/SHOW/EXPLAIN)。"""
        target = database or default_db
        safe = sqlguard.check(sql)
        rows = adapter.fetchall(safe, (), database=target)
        columns = list(rows[0].keys()) if rows else []
        return {
            "sql": safe,
            "database": target,
            "row_count": len(rows),
            "columns": columns,
            "rows": rows[:200],
        }

    registry.register_batch(
        [
            {
                "name": "list_databases",
                "description": _DESC["list_databases"],
                "parameters": {"type": "object", "properties": {}},
                "func": _list_databases,
            },
            {
                "name": "list_tables",
                "description": _DESC["list_tables"],
                "parameters": {
                    "type": "object",
                    "properties": {"database": {"type": "string", "description": "库名"}},
                    "required": ["database"],
                },
                "func": _list_tables,
            },
            {
                "name": "table_detail",
                "description": _DESC["table_detail"],
                "parameters": {
                    "type": "object",
                    "properties": {
                        "database": {"type": "string", "description": "库名"},
                        "table": {"type": "string", "description": "表名"},
                    },
                    "required": ["database", "table"],
                },
                "func": _table_detail,
            },
            {
                "name": "find_stale_tables",
                "description": _DESC["find_stale_tables"],
                "parameters": {
                    "type": "object",
                    "properties": {
                        "database": {"type": "string", "description": "库名"},
                        "days": {
                            "type": "integer",
                            "description": "多少天未更新算僵尸表 (默认 30)",
                            "default": 30,
                        },
                    },
                    "required": ["database"],
                },
                "func": _find_stale_tables,
            },
            {
                "name": "run_sql",
                "description": _DESC["run_sql"],
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sql": {"type": "string", "description": "只读 SQL (SELECT/SHOW/EXPLAIN)"},
                        "database": {
                            "type": "string",
                            "description": "目标库名 (可省略, 默认当前库)",
                        },
                    },
                    "required": ["sql"],
                },
                "func": _run_sql,
            },
        ]
    )
    return registry


def mount_mcp_tools(
    registry: ToolRegistry, servers: list[dict], timeout: float = 15
) -> tuple[list[Any], list[str]]:
    """把外部 MCP server 的工具挂载进注册表 (失败的服务器跳过不抛)。

    servers 配置项来自 Web 设置页 (mcp.json): {name, command, args, env, enabled}。
    返回 (clients, failed) — clients 用完后由调用方 close()。
    """
    from dbmeta.mcp_client import mount_mcp_servers

    return mount_mcp_servers(registry, servers, timeout=timeout)


__all__ = ["build_tool_registry", "mount_mcp_tools"]
