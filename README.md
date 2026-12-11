# dbmeta — 数据库 AI Agent

> 面向 DBA / 后端 / SRE 的**只读**数据库智能体：多实例接入、问库对话、一键体检、可扩展工具生态。

> **English TL;DR** — dbmeta is a **read-only-by-construction** database AI agent: point it at your MySQL/PostgreSQL instances, ask questions in natural language ("which tables are zombies?", "why is this DB so big?"), and get audited, limit-enforced answers. Ships as a Web UI, a CLI, and an MCP server. 3 experts analyze capacity / freshness / schema and produce archived health-check reports. Bring your own LLM (Zhipu / MiniMax / DeepSeek / OpenAI / Ollama). Governance-first: RBAC, one-time unguessable invite codes, tamper-evident audit trail, secrets redaction — the things you need before an AI is allowed near production data. MIT licensed; [docs](docs/) in Chinese, community 中文优先.

[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MySQL](https://img.shields.io/badge/MySQL-8.x%20%7C%20MariaDB-orange)](https://dev.mysql.com/doc/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-12%2B-336791)](https://www.postgresql.org/)

---

## 它是什么

把真实元数据交给 LLM，让它像 DBA 一样分析：**哪个库为什么这么大 / 哪些表是僵尸 / 这张表是干什么的 / 索引设计合理吗**。

三种使用形态，同一套能力：

| 形态 | 入口 | 适合 |
|---|---|---|
| **问库对话** | Web「问库对话」页 / MCP | 自然语言问库，AI 自主选工具取数后回答 |
| **一键体检** | Web「新建体检」/ CLI | 单库体检报告（容量/新鲜度/结构 3 专家 + 主编），可存档、可进 CI |
| **工具服务** | `dbmeta-mcp` (stdio) | 把只读 DB 能力挂给 Claude Code / OpenCode 等 MCP 客户端 |

## 核心特性

- **多实例**：MySQL / PostgreSQL 各可配多个连接，设置页管理，体检与对话按连接切换
- **只读守卫**：SQL 只允许 `SELECT/SHOW/EXPLAIN/WITH`，自动补 `LIMIT`，写操作与多语句一律拒绝
- **真·Agent 循环**：ReAct（思考 → 调工具 → 看结果 → 再思考），工具由 LLM 自主选择
- **多 Provider 降级**：智谱(Coding Plan) / MiniMax(TokenPlan) / DeepSeek / OpenAI / Ollama，按优先级自动 fallback
- **推理模型适配**：`temperature=0` + `reasoning_content` 兜底 + `<think>` 剥离
- **流式 + 可取消**：问库对话 SSE 实时推送每轮思考与工具调用，可随时取消
- **规划编排**：`plan_execute`（planner 拆子任务 → 专家并行 → aggregator 汇总），失败自动退化 parallel
- **跨会话记忆**：对话后自动提取长期事实（库表用途/结论），下次提问自动带上
- **MCP 双向**：既能当 MCP server 提供工具，也能挂载外部 MCP server 的工具
- **结构化日志 + 审计**：JSON lines 日志（request-id 贯穿）、密码/Key 全链路脱敏、审计留痕可查可导出

## 快速开始（3 分钟）

### 方式 A：docker compose 演示环境（推荐先体验）

```bash
cp .env.example .env      # 可选：填一个 LLM Key（不填也能起，只是体检/对话不可用）
docker compose up -d      # dbmeta + MySQL + PostgreSQL + Ollama + 演示数据
# 首次拉模型较慢：docker compose exec ollama ollama pull qwen3:4b
open http://localhost:8080   # admin / dbmeta
```

演示数据预置了「僵尸表 / 无主键表 / 大表 / 索引偏重」等典型问题，便于立刻看到体检效果。

### 方式 B：pip 安装

```bash
pip install "dbmeta[web]"

# 配置 (也可用 Web 设置页写入, 存 .env.runtime)
export MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=root MYSQL_PASSWORD=***
export DEEPSEEK_API_KEY=sk-***        # 或 ZHIPU_API_KEY / MINIMAX_API_KEY / OPENAI_API_KEY

dbmeta-web --port 5008                 # Web UI: http://127.0.0.1:5008
dbmeta report --database agent_base    # CLI 一键体检
```

详见 [docs/quickstart.md](docs/quickstart.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/quickstart.md](docs/quickstart.md) | 安装、配置、第一次体检/对话 |
| [docs/architecture.md](docs/architecture.md) | 架构总览、模块地图、数据流 |
| [docs/agent.md](docs/agent.md) | Agent 内核：工具、ReAct 循环、编排策略、记忆、推理模型适配 |
| [docs/mcp.md](docs/mcp.md) | 作为 MCP server 提供能力 / 挂载外部 MCP 工具 |
| [docs/api.md](docs/api.md) | HTTP API 参考（含 SSE、审计、日志） |
| [docs/operations.md](docs/operations.md) | 部署（Jenkins/Docker）、配置项、日志、审计、备份 |
| [docs/security.md](docs/security.md) | 安全模型：只读边界、认证、密钥、脱敏、审计 |
| [docs/security-advisories.md](docs/security-advisories.md) | 安全公告（漏洞披露与响应时间线） |
| [docs/development.md](docs/development.md) | 开发指南、测试、代码规范、扩展点 |

## 技术栈

- **后端**：Python 3.10+ / Flask / SQLite（会话·记忆·审计）/ pymysql / psycopg2 / openai SDK
- **前端**：Vue 3 + Element Plus + ECharts + Vite
- **Agent 内核**：自研薄内核（ToolRegistry + ReAct + LLRouter，约 600 行，零框架依赖）
- **协议**：MCP（2024-11 协议子集，stdio）
- **工程**：ruff（lint+format）/ pytest / Docker 多阶段 / Jenkins CI-CD

## Open-core 承诺

**开源版永远完整可用** —— 本仓库不是残缺的营销样品：

- 开源版包含全部核心能力：多实例接入、问库对话、体检报告、MCP 双向、RBAC 与多用户、邀请码注册、审计与脱敏、结构化日志
- 未来的商业版只在**治理深度**上做增量（企业 SSO / 多租户隔离 / SQL 审批流 / 配额与计费），**永远不会**把开源版已有的功能收回去或降级
- 安全问题的披露与响应公开记录于 [docs/security-advisories.md](docs/security-advisories.md)

## 许可

MIT，见 [LICENSE](LICENSE)。名称与商标使用政策见 [TRADEMARKS.md](TRADEMARKS.md)；贡献前请阅读 [CLA.md](CLA.md) 与 [CONTRIBUTING.md](CONTRIBUTING.md)。
