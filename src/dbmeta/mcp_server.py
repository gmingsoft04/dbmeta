"""
dbmeta.mcp_server — 把 dbmeta 的只读数据库能力暴露为 MCP server (stdio)

零依赖实现 MCP 的 JSON-RPC 2.0 子集 (initialize / tools/list / tools/call),
任何支持 stdio transport 的 MCP 客户端 (Claude Code / OpenCode / 其它 agent) 都能直接挂载:

    claude mcp add dbmeta -- python -m dbmeta.mcp_server --conn <连接名或 id> --database <库名>

协议要点:
  - 一行一个 JSON-RPC 消息 (Content-Length 头可选, 这里支持 NDJSON 风格)
  - initialize 返回 capabilities.tools + serverInfo
  - tools/list 返回工具 schema (与 LLM function-calling 同格式)
  - tools/call 执行工具, 返回 {content:[{type:"text",text:...}], isError:bool}

安全: 全部工具只读; run_sql 经 sqlguard 过滤 (仅 SELECT/SHOW/EXPLAIN + 自动 LIMIT)。
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from dbmeta import __version__
from dbmeta.adapters import get_adapter
from dbmeta.agent_tools import build_tool_registry

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "dbmeta", "version": __version__}


class MCPServer:
    """MCP stdio server: 暴露只读 DB 工具。"""

    def __init__(self, adapter, database: str | None = None):
        self.adapter = adapter
        self.database = database
        self.registry = build_tool_registry(adapter, database)

    # ===== JSON-RPC 处理 =====
    def handle(self, req: dict) -> dict | None:
        method = req.get("method")
        rid = req.get("id")
        params = req.get("params") or {}

        if method == "initialize":
            return self._ok(
                rid,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            )
        if method in ("notifications/initialized", "initialized"):
            return None  # 通知无需响应
        if method == "ping":
            return self._ok(rid, {})
        if method == "tools/list":
            return self._ok(rid, {"tools": self.registry.get_schemas()})
        if method == "tools/call":
            return self._call_tool(rid, params)
        if rid is None:
            return None
        return self._err(rid, -32601, f"method not found: {method}")

    def _call_tool(self, rid: Any, params: dict) -> dict:
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        if name not in self.registry.list_tools():
            return self._err(rid, -32602, f"unknown tool: {name}")
        raw = self.registry.execute(name, args)
        try:
            parsed = json.loads(raw)
            is_error = isinstance(parsed, dict) and "error" in parsed
        except ValueError:
            is_error = False
        return self._ok(
            rid,
            {
                "content": [{"type": "text", "text": raw}],
                "isError": bool(is_error),
            },
        )

    @staticmethod
    def _ok(rid: Any, result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    @staticmethod
    def _err(rid: Any, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}

    # ===== stdio 主循环 =====
    def serve(self, stdin=None, stdout=None) -> None:
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except ValueError:
                continue
            resp = self.handle(req)
            if resp is not None:
                stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                stdout.flush()


def _connections_file() -> Any:
    """连接配置文件路径 (与运行时配置同目录, 不依赖 web 模块 → 无需 flask)。"""
    import os
    from pathlib import Path

    explicit = os.environ.get("DBMETA_RUNTIME_ENV")
    if explicit:
        base = Path(explicit).parent
    else:
        container = Path("/app")
        base = container if container.is_dir() else Path(__file__).resolve().parents[2]
    return base / "connections.json"


def _load_connections() -> list[dict]:
    """读取已保存的连接 (Web 设置页保存的)。"""
    fp = _connections_file()
    if not fp.exists():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("connections", []) if isinstance(data, dict) else data
    return [c for c in items if isinstance(c, dict) and c.get("id")]


def _resolve_adapter(conn: str | None, db_type: str | None = None):
    """按连接 id/名称 解析 adapter; 未指定则按 db_type/环境变量。"""
    if conn:
        for c in _load_connections():
            if c.get("id") == conn or c.get("name") == conn:
                return get_adapter(config=c)
        raise SystemExit(f"找不到连接: {conn} (先用 Web 设置页添加连接)")
    return get_adapter(db_type)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="dbmeta MCP server (stdio, 只读)")
    ap.add_argument("--conn", help="连接 id 或名称 (来自 Web 设置页的连接管理)")
    ap.add_argument("--database", help="默认目标库 (可选)")
    ap.add_argument("--db-type", dest="db_type", help="mysql / postgres (未指定 --conn 时)")
    args = ap.parse_args(argv)

    adapter = _resolve_adapter(args.conn, args.db_type)
    server = MCPServer(adapter, args.database)
    server.serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
