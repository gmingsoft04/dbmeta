# 架构总览

## 分层

```
┌─────────────────────────────────────────────────────────────┐
│ 前端 (Vue 3 + Element Plus)                                  │
│   仪表板 / 报告历史 / 问库对话(SSE) / 设置(连接·LLM·MCP)        │
└───────────────┬─────────────────────────────────────────────┘
                │ HTTP / SSE (JSON)
┌───────────────▼─────────────────────────────────────────────┐
│ web.py — Flask 应用                                          │
│  · 认证守卫 (session cookie)  · request-id / 结构化日志        │
│  · 审计埋点 (audit.py)      · 路由: databases/tables/report  │
│    chat(start·stream·cancel)/connections/settings/mcp/audit  │
└──┬──────────────┬──────────────┬──────────────┬─────────────┘
   │              │              │              │
┌──▼───────┐ ┌────▼─────────┐ ┌──▼──────────┐ ┌─▼──────────────┐
│pipeline  │ │agent_core   │ │ chat.py     │ │ mcp_client.py   │
│体检编排   │ │ToolRegistry │ │ 问库对话     │ │ 挂载外部 MCP   │
│          │ │ReAct Agent  │ │ (ReAct+记忆) │ │                │
│          │ │LLMRouter    │ └─────────────┘ └────────────────┘
│          │ └──────────────┘
└──┬───────┘
   │
┌──▼──────────────┐   ┌──────────────────┐   ┌────────────────┐
│adapters/        │   │ orchestrator.py  │   │ sqlguard.py    │
│MySQL/PostgreSQL │   │ 多专家编排+LLM路由 │   │ 只读 SQL 守卫   │
│(显式连接参数)   │   │                  │   │                │
└──┬──────────────┘   └──────────────────┘   └────────────────┘
   │
┌──▼──────────────┐   ┌──────────────────┐   ┌────────────────┐
│tools.py         │   │ chatstore.py     │   │ audit.py       │
│元数据采集        │   │ 会话/消息/记忆    │   │ 审计留痕       │
│(只读 SQL)       │   │ (SQLite)         │   │ (SQLite)       │
└─────────────────┘   └──────────────────┘   └────────────────┘
```

## 关键数据流

### 问库对话（agent 模式）

```
POST /api/chat/start
  → 建会话 + 落库 user 消息 + 起后台线程
      → 查记忆 (memories) → 挂载 MCP server (子进程) → 组装工具注册表
      → ReAct 循环: LLM → tool_calls → 执行(只读守卫) → 结果回灌 → …
      → 落库 assistant 消息(答案+SQL+轨迹) → 提取记忆 → 写审计
GET /api/chat/stream/<tid>   (SSE: progress 事件 → 最终 result)
POST /api/chat/cancel/<tid>  (Event → ReAct 每轮前检查 → 中止)
```

### 一键体检

```
POST /api/report
  → collect_snapshot(adapter)  # 业务库/表清单/僵尸表 (一次采集)
  → 策略:
      parallel       3 专家并行 → 主编汇总
      sequential     专家串行(可见前序结论) → 主编汇总
      plan_execute   planner 拆子任务 → 专家并行 → aggregator 汇总
  → 专家 (声明了 tools: 时) 为 ReAct agent, 共享工具集与 MCP 客户端
  → write_report → Markdown 落盘 (reports/)
```

## 存储位置

| 数据 | 本地 | 容器 |
|---|---|---|
| 运行时配置 (LLM key 等) | `.env.runtime` | `/data/.env.runtime` |
| 数据库连接 | `connections.json` | `/data/connections.json` |
| MCP 服务配置 | `mcp.json` | `/data/mcp.json` |
| 会话 / 消息 / 轨迹 / 记忆 | `chat.db` (SQLite) | `/data/chat.db` |
| 审计日志 | `audit.db` (SQLite) | `/data/audit.db` |
| 体检报告 | `reports/*.md` | `/reports/*.md` |

容器内 `/data` 与 `/reports` 为 docker 卷，重建容器不丢。

## 扩展点

| 想加什么 | 改哪里 | 成本 |
|---|---|---|
| 新的数据库类型 | `adapters/` 实现 `BaseAdapter` + `get_adapter()` 注册 | ~150 行 |
| 新的 LLM provider | `orchestrator.get_provider()` 候选表 + `_DEFAULT_*` | ~5 行 |
| 新的分析视角 | `experts.yaml` 加一个 executor | YAML |
| 新的工具 | `agent_tools.py` 注册（或做成 MCP server 挂载） | ~20 行 |
| 新的编排策略 | `plan_execute.py` / `orchestrator.py` 加一个函数 | ~100 行 |
| 领域知识/流程 | `experts.yaml` 的 system_prompt | YAML |

详见 [agent.md](agent.md) 与 [development.md](development.md)。
