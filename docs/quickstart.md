# 快速开始

## 1. 安装

```bash
pip install "dbmeta[web]"        # 含 Web UI (flask/flask-cors)
# 仅 CLI:
pip install dbmeta
```

开发安装：

```bash
git clone <repo> && cd dbmeta
pip install -e ".[dev,web]"
```

## 2. 配置

### 方式 A：环境变量（推荐用于容器）

```bash
# MySQL
export DB_TYPE=mysql
export MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=root MYSQL_PASSWORD=***
# PostgreSQL
# export DB_TYPE=postgres PG_HOST=127.0.0.1 PG_PORT=5432 PG_USER=postgres PG_PASSWORD=***

# 至少一个 LLM Provider（二选一即可）
export DEEPSEEK_API_KEY=sk-***      # 或 ZHIPU_API_KEY / MINIMAX_API_KEY / OPENAI_API_KEY
# export OLLAMA_BASE_URL=http://localhost:11434/v1 OLLAMA_MODEL=qwen3:4b   # 本地免费
```

### 方式 B：Web 设置页（运行时写入，立即生效）

启动后打开 `http://127.0.0.1:5008` → 「设置」页：

- **数据库连接**：可添加多个 MySQL / PostgreSQL 连接（名称、主机、端口、账号、密码），「测试」按钮验证连通
- **LLM Provider**：选默认 provider + 填 Key + 「刷新」自动拉取该服务商的模型列表下拉选择
- **MCP 工具服务**：挂载外部 MCP server（stdio），其工具会加入问库对话与体检的工具集

设置写入运行时的 `.env.runtime`（与运行时配置同目录，容器内 `/data/.env.runtime`），**留空即清除**。

## 3. 使用

### CLI 体检

```bash
dbmeta doctor                          # 连通性 + LLM 可用性自检
dbmeta list-databases                  # 业务库清单
dbmeta report --database agent_base     # 生成体检报告 (默认 ./reports)
dbmeta report --database agent_base --strategy plan_execute   # 规划式体检
```

### Web UI

| 页面 | 用途 |
|---|---|
| 健康仪表板 | 各实例业务库容量分布、Top 表；按连接切换 |
| 报告历史 | 历史体检报告、来源实例、导出 |
| 问库对话 | 自然语言问库（只读）、SSE 流式进度、可取消、轨迹可展开、跨会话记忆 |
| 设置 | 连接管理、LLM Provider、MCP 服务 |

### 作为 MCP server

```bash
dbmeta-mcp --conn local-mysql          # 把只读 DB 工具挂给任意 MCP 客户端
python -m dbmeta.mcp_server --db-type mysql
```

客户端挂载示例：

```bash
claude mcp add dbmeta -- dbmeta-mcp --conn local-mysql
```

## 4. 验证

```bash
dbmeta doctor
```

期望：`DB` 与 `LLM` 两项均 ok。若 LLM 报 `402` 为余额不足、`429` 为限流、`Connection error` 为网络/代理问题。

## 常见问题

**Q: 设置页保存后不生效？**
A: 检查是否用了旧前端缓存（Ctrl+F5）；旧版设置页会预填 ollama 默认值导致 `auto` 模式误选 ollama。

**Q: 体检很慢？**
A: 专家会自主调用工具多次取数（M3.1-Flash 约 2-4 分钟）。可换更大的模型或用 `--strategy parallel`（默认）。

**Q: 问库回答里混英文？**
A: 推理模型（GLM-5.x / MiniMax-M / deepseek-v）思考在 `reasoning_content`，已做兜底与 `<think>` 剥离；若仍夹杂，用 `/api/settings` 把 `*_model` 换成非推理模型。

更多见 [operations.md](operations.md) 与 [security.md](security.md)。
