# Agent 内核

## 设计取舍

一句话：**薄而正确的 ReAct 内核**（约 600 行，零框架依赖），而不是引入 LangChain / CrewAI / AutoGen 这类重量框架。

原因：
- 我们的场景（只读元数据分析）任务边界清晰，通用框架的多层抽象反而增加调试成本
- function-calling 已是 SDK 原生能力，框架的核心价值（工具封装/循环）自研成本极低
- 需要完全掌控：只读边界、审计埋点、推理模型参数、SSE 取消 —— 这些在通用框架里都要"绕过"

## 三件套

### 1. ToolRegistry — 工具注册表

```python
from dbmeta.agent_core import ToolRegistry

registry = ToolRegistry()


@registry.tool(description="列出业务库")
def list_databases() -> dict: ...


schemas = registry.get_schemas()  # OpenAI function-calling 格式
raw = registry.execute("list_databases", {})  # JSON 字符串(异常也包装成 JSON)
```

- 函数签名 → JSON Schema 自动生成（类型、默认值、必填、docstring 参数说明）
- LLM 常把数字/布尔当字符串传 → 执行前按 schema 强制转换
- 工具执行异常不抛出，包装为 `{"error": ...}` 交回模型自行纠错

### 2. Agent — ReAct 循环

```
messages = [system, (history), user]
for i in range(max_iterations):
    content, tool_calls, usage = router.call(messages, tools=schemas)
    if not tool_calls: return 最终答案
    执行所有 tool_calls → 结果以 tool 消息回灌 → 继续
超过 max_iterations → 强制总结一轮
```

- `trajectory` 记录每轮（思考内容、工具名、参数、结果预览）→ 落库 → 前端可展开
- `tool_calls_count` / token 用量回传给上层（审计与成本核算）

### 3. LLMRouter — 多 provider 路由

- 候选顺序：`LLM_PROVIDER` 指定优先，其余按已配置 key 的顺序（zhipu/minimax/deepseek/openai/ollama）
- **降级**：单 provider 失败（余额不足/限流/网络）自动换下一个
- **推理模型适配**：`glm-5*` / `minimax-m*` / `deepseek-v*` → 不传 `temperature`（等价 0）
- **内容提取**：`content` 为空时回退 `reasoning_content`；剥离 `<think>...</think>`

## 工具集（只读）

`agent_tools.py` 内置 5 个：

| 工具 | 作用 |
|---|---|
| `list_databases` | 实例内业务库 + 容量/表数/最近更新 |
| `list_tables` | 某库表清单（行数/大小/引擎/注释/新鲜度） |
| `table_detail` | 表结构 + 索引 + 样本行 |
| `find_stale_tables` | 僵尸表（超过 N 天未更新） |
| `run_sql` | 自由只读 SQL（经 sqlguard，自动 LIMIT 200） |

外接 MCP server 的工具以 `mcp_{服务名}_{工具名}` 挂进同一注册表（见 [mcp.md](mcp.md)）。

## 只读边界（sqlguard）

```python
from dbmeta.sqlguard import check

check("SELECT * FROM t")  # → 'SELECT * FROM t\nLIMIT 200'
check("DROP TABLE users")  # → SQLRejected
```

- 仅允许 `SELECT / SHOW / EXPLAIN / DESC / WITH`
- 拒绝多语句、`INTO OUTFILE`、`FOR UPDATE/SHARE`、睡眠函数、`WITH` 内的写操作
- 注释剥离后再判定（防止 `-- select` 伪装）

## 编排策略（体检）

| 策略 | 流程 | 适用 |
|---|---|---|
| `parallel`（默认） | 3 专家并行 → 主编汇总 | 常规体检，最快 |
| `sequential` | 专家串行（可见前序结论） | 需递进分析 |
| `plan_execute` | planner 拆 2-4 子任务 → 专家并行 → aggregator 汇总 | 复杂/开放性体检 |

`plan_execute` 降级：planner 缺失或输出不可解析 → 自动退化 `parallel`（弱模型常见）。

## 跨会话记忆

- 对话成功后由 LLM 抽取「值得长期记住的事实」（库表用途/规模/结论），写入 `memories` 表
- 下次提问按连接检索最近 20 条，注入 system prompt 的「已知背景」段
- 存储：`chat.db`（SQLite），可随时清理

## 扩展一个新工具

```python
# src/dbmeta/agent_tools.py
def _my_tool(schema: str) -> dict:
    """描述给模型看的一句话。"""
    return {"ok": True}


registry.register_batch(
    [
        {
            "name": "my_tool",
            "description": "做什么",
            "parameters": {"type": "object", "properties": {"schema": {"type": "string"}}},
            "func": _my_tool,
        }
    ]
)
```

或更省事：写一个 MCP server，在设置页挂载（无需改代码）。
