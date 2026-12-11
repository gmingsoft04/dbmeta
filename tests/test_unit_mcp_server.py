"""单元测试: dbmeta 只读工具集 + MCP server — mock adapter, 无网络/无数据库。"""

import json

import pytest

from dbmeta.agent_tools import build_tool_registry
from dbmeta.mcp_server import MCPServer

pytestmark = pytest.mark.unit


class FakeAdapter:
    name = "mysql"

    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [{"n": 1}]
        self.executed = []

    def fetchall(self, sql, args=(), database=None):
        self.executed.append((sql, database))
        return self.rows


def _registry(adapter=None, database=None):
    return build_tool_registry(adapter or FakeAdapter(), database)


# ===== 工具集 =====


def test_registry_exposes_five_readonly_tools():
    reg = _registry()
    names = set(reg.list_tools())
    assert names == {
        "list_databases",
        "list_tables",
        "table_detail",
        "find_stale_tables",
        "run_sql",
    }


def test_schemas_have_function_shape():
    reg = _registry()
    for s in reg.get_schemas():
        assert s["type"] == "function"
        assert s["function"]["name"]
        assert s["function"]["description"]
        assert s["function"]["parameters"]["type"] == "object"


def test_run_sql_is_guarded_and_gets_limit():
    a = FakeAdapter()
    reg = _registry(a)
    out = json.loads(reg.execute("run_sql", {"sql": "SELECT * FROM t"}))
    assert out["sql"].endswith("LIMIT 200")
    assert a.executed[0][0].endswith("LIMIT 200")


def test_run_sql_rejects_write_statement():
    reg = _registry()
    out = json.loads(reg.execute("run_sql", {"sql": "DROP TABLE users"}))
    assert "error" in out


def test_run_sql_uses_default_database():
    a = FakeAdapter()
    reg = _registry(a, database="mydb")
    out = json.loads(reg.execute("run_sql", {"sql": "SELECT 1"}))
    assert out["database"] == "mydb"
    assert a.executed[0][1] == "mydb"


# ===== MCP server =====


def _mcp(adapter=None, database=None):
    return MCPServer(adapter or FakeAdapter(), database)


def test_mcp_initialize_and_tools_list():
    mcp = _mcp()
    resp = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert resp["result"]["capabilities"]["tools"] is not None
    assert resp["result"]["serverInfo"]["name"] == "dbmeta"

    resp2 = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = resp2["result"]["tools"]
    assert len(tools) == 5
    assert {t["function"]["name"] for t in tools} >= {"run_sql", "list_databases"}


def test_mcp_tools_call_executes():
    mcp = _mcp()
    resp = mcp.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "run_sql", "arguments": {"sql": "SELECT 1"}},
        }
    )
    result = resp["result"]
    assert result["isError"] is False
    payload = json.loads(result["content"][0]["text"])
    assert "sql" in payload


def test_mcp_unknown_tool_errors():
    mcp = _mcp()
    resp = mcp.handle(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "nope", "arguments": {}},
        }
    )
    assert resp["error"]["code"] == -32602


def test_mcp_notification_has_no_response():
    mcp = _mcp()
    assert mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_mcp_stdio_loop():
    import io

    stdin = io.StringIO(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        + "\n"
    )
    stdout = io.StringIO()
    _mcp().serve(stdin, stdout)
    lines = [x for x in stdout.getvalue().splitlines() if x.strip()]
    assert len(lines) == 2
    assert json.loads(lines[0])["id"] == 1
    assert len(json.loads(lines[1])["result"]["tools"]) == 5
