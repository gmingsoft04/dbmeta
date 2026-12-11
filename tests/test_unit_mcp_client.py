"""单元测试: MCP 客户端 (stdio) + 挂载进工具注册表 — 真子进程, 无网络。"""

import json
import sys
from pathlib import Path

import pytest

from dbmeta.agent_core.tool_registry import ToolRegistry
from dbmeta.agent_tools import mount_mcp_tools
from dbmeta.mcp_client import MCPClientError, MCPStdioClient

pytestmark = pytest.mark.unit

FAKE = str(Path(__file__).parent / "fake_mcp_server.py")


def _client():
    return MCPStdioClient(name="fake", command=sys.executable, args=[FAKE])


# ===== 客户端 =====


def test_initialize_and_list_tools():
    c = _client()
    try:
        c.start(timeout=15)
        assert c.server_info.get("name") == "fake-mcp"
        tools = c.list_tools(timeout=15)
        names = {t["name"] for t in tools}
        assert {"echo", "add"} <= names
        echo = next(t for t in tools if t["name"] == "echo")
        assert echo["inputSchema"]["properties"]["text"]["type"] == "string"
    finally:
        c.close()


def test_call_tool():
    c = _client()
    try:
        c.start(timeout=15)
        c.list_tools(timeout=15)
        assert c.call_tool("echo", {"text": "你好"}, timeout=15) == "echo: 你好"
        assert c.call_tool("add", {"a": 2, "b": 3}, timeout=15) == "5"
    finally:
        c.close()


def test_unknown_tool_raises():
    c = _client()
    try:
        c.start(timeout=15)
        with pytest.raises(MCPClientError):
            c.call_tool("nope", {}, timeout=15)
    finally:
        c.close()


def test_bad_command_raises():
    c = MCPStdioClient(name="bad", command="definitely-not-a-command-xyz")
    with pytest.raises(MCPClientError):
        c.start(timeout=10)


def test_timeout_on_slow_server():
    c = MCPStdioClient(name="slow", command=sys.executable, args=[FAKE, "--slow"])
    try:
        c.start(timeout=15)
        with pytest.raises(MCPClientError):
            c.call_tool("echo", {"text": "x"}, timeout=2)
    finally:
        c.close()


def test_close_is_idempotent():
    c = _client()
    c.start(timeout=15)
    c.close()
    c.close()


# ===== 挂载进工具注册表 =====


def test_mount_namespaces_tools_and_executes():
    reg = ToolRegistry()
    clients, failed = mount_mcp_tools(
        reg, [{"name": "fake", "command": sys.executable, "args": [FAKE], "enabled": True}]
    )
    try:
        assert failed == []
        assert len(clients) == 1
        names = reg.list_tools()
        assert "mcp_fake_echo" in names
        assert "mcp_fake_add" in names
        out = json.loads(reg.execute("mcp_fake_echo", {"text": "hi"}))
        assert "echo: hi" in out
    finally:
        for c in clients:
            c.close()


def test_mount_skips_disabled_and_reports_failure():
    reg = ToolRegistry()
    clients, failed = mount_mcp_tools(
        reg,
        [
            {"name": "off", "command": sys.executable, "args": [FAKE], "enabled": False},
            {"name": "broken", "command": "definitely-not-a-command-xyz"},
        ],
    )
    try:
        assert clients == []
        assert failed == ["broken"]
        assert reg.list_tools() == []
    finally:
        for c in clients:
            c.close()


def test_mount_uses_env_for_server():
    """env 传给子进程 (如 API_KEY)。"""
    reg = ToolRegistry()
    clients, failed = mount_mcp_tools(
        reg,
        [
            {
                "name": "fake",
                "command": sys.executable,
                "args": [FAKE],
                "env": {"FAKE_ENV": "1"},
                "enabled": True,
            }
        ],
    )
    try:
        assert failed == []
        assert "mcp_fake_echo" in reg.list_tools()
    finally:
        for c in clients:
            c.close()
