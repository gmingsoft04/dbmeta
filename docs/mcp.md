# MCP 集成

dbmeta 与 MCP 的关系是**双向**的：

- **作为 MCP server**：把只读数据库能力（5 个工具）暴露给任意 MCP 客户端（Claude Code / OpenCode / 其它 Agent）
- **作为 MCP client**：挂载外部 MCP server 的工具，问库对话与体检专家可自主调用

## 一、作为 MCP Server

### 启动

```bash
dbmeta-mcp --conn local-mysql            # 用设置页保存的连接
dbmeta-mcp --conn local-mysql --database agent_base   # 指定默认库
python -m dbmeta.mcp_server --db-type mysql          # 不经连接管理, 走环境变量
```

参数：

| 参数 | 说明 |
|---|---|
| `--conn` | 连接 id 或名称（来自设置页）；省略则用 `DB_TYPE`/`MYSQL_*`/`PG_*` 环境变量 |
| `--database` | 默认目标库（`run_sql` 未指定库时使用） |
| `--db-type` | mysql / postgres（未用 `--conn` 时生效） |

### 协议

实现 MCP `2024-11-05` 的 JSON-RPC 2.0 子集，stdio transport，NDJSON（一行一个消息）：

| 方法 | 说明 |
|---|---|
| `initialize` | 返回 protocolVersion / capabilities.tools / serverInfo |
| `notifications/initialized` | 通知，无响应 |
| `tools/list` | 返回工具 schema（与 LLM function-calling 同格式） |
| `tools/call` | 执行工具，返回 `{content:[{type:"text",text:...}], isError:bool}` |

错误通过 `isError:true` + JSON 载荷表达（如"表不存在"），不抛协议级异常。

### 挂载到客户端

```bash
# Claude Code
claude mcp add dbmeta -- dbmeta-mcp --conn local-mysql

# OpenCode / 其它: 在其 MCP 配置里加
{ "mcpServers": { "dbmeta": { "command": "dbmeta-mcp", "args": ["--conn", "local-mysql"] } } }
```

### 示例（stdio 手工验证）

```bash
printf '%s\n' \
 '{"jsonrpc":"2.0","id":1,"method":"initialize"}' \
 '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
 '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_databases","arguments":{}}}' \
 | dbmeta-mcp --db-type mysql
```

## 二、作为 MCP Client（挂载外部工具）

### 配置

Web「设置」→「MCP 工具服务」→ 新增：

| 字段 | 示例 |
|---|---|
| 名称 | `知识库`（用于工具命名空间 `mcp_知识库_xxx`） |
| 命令 | `python` / `npx` / `uvx` |
| 参数 | 每行一个，如 `-m` `my_mcp_server` |
| 环境变量 | JSON，如 `{"API_KEY":"xxx"}` |

保存到 `mcp.json`（容器 `/data/mcp.json`）。「测试连接」会真实启动 server、握手并列出其工具。

### 生命周期

- 每次问库对话/体检开始时拉起所挂载的 server 子进程，`initialize` + `tools/list` 后并入工具注册表
- 对话结束（或异常）时关闭子进程
- 同一 server 在一次体检内被多个专家共享（并行专家共用一个客户端，请求串行化防写入交错）
- 某个 server 启动失败 → 只跳过该 server 并在进度里提示，不影响整体

### 命名空间

外部工具统一前缀 `mcp_{服务名}_{工具名}`，避免与内置只读工具或彼此重名。

### 安全性

- 挂载的 server 由服务端进程启动执行，仅管理员（已登录）可配置
- 外部工具的返回值会进入 LLM 上下文 → 存在提示注入风险，请只挂载可信 server
- 内置 DB 工具仍受 sqlguard 保护（外部 server 不经此守卫）

## 三、自建一个 MCP server（最小示例）

```python
# my_mcp_server.py — NDJSON stdio, 只需实现 4 个方法
import json, sys

TOOLS = [
    {
        "name": "grep_log",
        "description": "在日志里找关键字",
        "inputSchema": {
            "type": "object",
            "properties": {"kw": {"type": "string"}},
            "required": ["kw"],
        },
    }
]

for line in sys.stdin:
    req = json.loads(line)
    m, rid = req.get("method"), req.get("id")
    if m == "initialize":
        resp = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "my", "version": "1.0"},
        }
    elif m == "tools/list":
        resp = {"tools": TOOLS}
    elif m == "tools/call":
        p = req.get("params", {})
        resp = {"content": [{"type": "text", "text": "结果…"}], "isError": False}
    else:
        continue
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": resp}) + "\n")
    sys.stdout.flush()
```

在设置页挂载 `python my_mcp_server.py` 即可用。
