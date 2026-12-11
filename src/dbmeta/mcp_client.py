"""
dbmeta.mcp_client — MCP 客户端 (stdio transport, 零依赖)

挂载外部 MCP server: 启动子进程 → initialize → tools/list → tools/call → close。
协议为 NDJSON (一行一个 JSON-RPC 消息), 与 dbmeta.mcp_server 自身实现一致,
兼容任何 stdio transport 的 MCP server。

用法:
    client = MCPStdioClient(name="fs", command="mcp-server-fs", args=["/data"])
    client.start(timeout=10)              # initialize 握手
    tools = client.list_tools(timeout=10) # [{"name","description","inputSchema"}]
    text = client.call_tool("read_file", {"path": "a.txt"}, timeout=30)  # str
    client.close()
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time

from dbmeta.agent_core.tool_registry import ToolRegistry

PROTOCOL_VERSION = "2024-11-05"


class MCPClientError(RuntimeError):
    """MCP 客户端错误 (启动/超时/协议/工具执行)。"""


class MCPStdioClient:
    """单个 MCP server 的 stdio 客户端 (一次性会话, 用完 close)。"""

    def __init__(
        self,
        name: str,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.command = command
        self.args = args or []
        self.env_extra = env or {}
        self._proc: subprocess.Popen | None = None
        self._queue: queue.Queue | None = None
        self._reader: threading.Thread | None = None
        self._lock = (
            threading.Lock()
        )  # 串行化 请求写入+响应等待 (多线程共享同一 server 时防写入交错)
        self._ids = 0
        self.server_info: dict = {}
        self.tools: list[dict] = []

    # ===== 生命周期 =====

    def start(self, timeout: float = 15) -> None:
        """启动子进程并完成 initialize 握手。"""
        env = dict(os.environ)
        env.update({k: str(v) for k, v in self.env_extra.items()})
        try:
            self._proc = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,  # server 的日志进 stderr, 不读防管道堵塞
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                cwd=env.get("DBMETA_MCP_CWD") or None,
            )
        except OSError as e:
            raise MCPClientError(f"启动 MCP server '{self.name}' 失败: {e}") from e

        self._queue: queue.Queue = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

        self._initialize(timeout)

    def _read_loop(self) -> None:
        """后台线程: 逐行读 stdout 入队 (服务器日志/通知/响应混排, 统一入队由 _rpc 过滤)。"""
        assert self._proc is not None and self._proc.stdout is not None
        for line in self._proc.stdout:
            self._queue.put(line)
        self._queue.put(None)  # EOF

    def _rpc(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        """发一个请求并等待同 id 的响应 (跳过通知行)。"""
        with self._lock:
            return self._rpc_locked(method, params, timeout)

    def _rpc_locked(self, method: str, params: dict | None, timeout: float) -> dict:
        if self._proc is None or self._proc.poll() is not None:
            raise MCPClientError(f"MCP server '{self.name}' 已退出")
        self._ids += 1
        rid = self._ids
        req = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            req["params"] = params
        assert self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise MCPClientError(f"MCP server '{self.name}' 写入失败: {e}") from e

        deadline = time.time() + timeout
        while time.time() < deadline:
            remain = max(0.05, deadline - time.time())
            try:
                line = self._queue.get(timeout=remain)
            except queue.Empty:
                break
            if line is None:  # EOF
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # 非 JSON 行 (日志) 忽略
            if msg.get("id") != rid:
                continue  # 通知/其它请求忽略
            if "error" in msg:
                err = msg["error"]
                raise MCPClientError(
                    f"MCP server '{self.name}' 返回错误 {err.get('code')}: {err.get('message')}"
                )
            return msg.get("result") or {}
        raise MCPClientError(f"MCP server '{self.name}' 响应超时 ({timeout}s): {method}")

    def _initialize(self, timeout: float) -> None:
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "dbmeta", "version": "0.5.0"},
            },
            timeout=timeout,
        )
        self.server_info = result.get("serverInfo", {})
        # 握手完成通知
        try:
            assert self._proc is not None and self._proc.stdin is not None
            self._proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
            )
            self._proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def list_tools(self, timeout: float = 15) -> list[dict]:
        """拉取工具清单 [{name, description, inputSchema}]。"""
        result = self._rpc("tools/list", {}, timeout=timeout)
        self.tools = [
            {
                "name": t.get("name", ""),
                "description": t.get("description", ""),
                "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
            }
            for t in result.get("tools", [])
            if t.get("name")
        ]
        return self.tools

    def call_tool(self, name: str, arguments: dict | None = None, timeout: float = 60) -> str:
        """调用工具, 返回合并后的文本结果。"""
        result = self._rpc(
            "tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout
        )
        parts = []
        for c in result.get("content", []) or []:
            if c.get("type") == "text":
                parts.append(c.get("text", ""))
        text = "\n".join(p for p in parts if p)
        if result.get("isError"):
            raise MCPClientError(f"工具 '{name}' 执行失败: {text[:200]}")
        return text or "(无输出)"

    def close(self) -> None:
        """关闭子进程 (幂等)。"""
        if self._proc is None:
            return
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        self._proc = None


def mount_mcp_servers(
    registry: ToolRegistry,
    servers: list[dict],
    timeout: float = 15,
) -> tuple[list[MCPStdioClient], list[str]]:
    """把 MCP server 配置列表挂载进工具注册表。

    servers 项: {name, command, args?, env?, enabled?} (来自设置页 mcp.json)。
    工具命名: mcp_{server名}_{工具名} (防与内置工具/其它 server 冲突)。

    返回 (已启动的 clients, 挂载失败的服务器名列表) — 失败不抛异常,
    由调用方决定是否提示 (聊天不应因单个 MCP server 挂掉而整体失败)。
    """
    clients: list[MCPStdioClient] = []
    failed: list[str] = []

    def _passthrough() -> dict:
        return {}

    for cfg in servers or []:
        if not cfg.get("enabled", True):
            continue
        name = str(cfg.get("name") or "").strip()
        command = str(cfg.get("command") or "").strip()
        if not name or not command:
            continue
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
        try:
            client = MCPStdioClient(
                name=name,
                command=command,
                args=[str(a) for a in cfg.get("args", [])],
                env=cfg.get("env") or {},
            )
            client.start(timeout=timeout)
            tools = client.list_tools(timeout=timeout)
            for t in tools:
                full = f"mcp_{safe}_{t['name']}"
                registry.register(
                    name=full,
                    description=(f"[MCP:{name}] {t.get('description') or t['name']}"),
                    parameters=t.get("inputSchema") or _passthrough(),
                    func=(lambda cl, tn: lambda **kw: cl.call_tool(tn, kw))(client, t["name"]),
                )
            clients.append(client)
        except Exception:
            failed.append(name)
            continue
    return clients, failed
