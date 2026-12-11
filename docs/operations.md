# 运维手册

## 部署形态

| 形态 | 适用 | 说明 |
|---|---|---|
| 本地 CLI | 开发者 | `pip install -e ".[dev,web]"` |
| Docker | 单机 | `docker build -t dbmeta . && docker run ...` |
| Jenkins CI/CD | 生产 | 见 [Jenkinsfile](../Jenkinsfile)：lint → test → build → push → deploy → smoke |

生产镜像：多阶段（node:22-alpine 构建前端 → python:3.12-slim 运行时），非 root 用户（uid 10001），时区 Asia/Shanghai。

### 容器运行要点

```bash
docker volume create dbmeta-reports        # 报告
docker volume create dbmeta-reports-config # 配置/会话/记忆/审计
docker run -d --name dbmeta-app --restart=unless-stopped \
  -p 8080:5008 \
  -v dbmeta-reports:/reports \
  -v dbmeta-reports-config:/data \
  -e DBMETA_AUTH_USER -e DBMETA_AUTH_PASSWORD -e DBMETA_SECRET_KEY \
  -e TZ=Asia/Shanghai \
  registry.example.com/dbmeta:VERSION
```

`/data` 卷必须可被 uid 10001 写入（否则设置页保存会 `Permission denied`）；Jenkinsfile 已在部署时自动 `chown -R 10001:0`。

## 配置项

### 运行时

| 变量 | 默认 | 说明 |
|---|---|---|
| `DBMETA_AUTH_USER` / `DBMETA_AUTH_PASSWORD` | admin / dbmeta | 登录账号（**生产必须改**） |
| `DBMETA_AUTH_ENABLED` | 1 | 设 0 关闭认证（仅本地） |
| `DBMETA_SECRET_KEY` | 内置弱值 | session 签名密钥，生产必须改 |
| `DBMETA_SESSION_DAYS` | 7 | session 有效期 |
| `DBMETA_RUNTIME_ENV` | 见下 | 运行时配置文件路径 |
| `DBMETA_WEBUI_DIST` | 包内 dist | 前端产物目录 |
| `DBMETA_REPORTS_DIR` | ./reports | 报告目录 |

### 数据库（单机模式）

`DB_TYPE` / `MYSQL_HOST|PORT|USER|PASSWORD` / `PG_HOST|PORT|USER|PASSWORD|DATABASE`。多实例请用 Web 设置页（连接管理），无需环境变量。

### LLM

`LLM_PROVIDER`（默认 provider）、`{ZHIPU,OPENAI,DEEPSEEK,MINIMAX,OLLAMA}_{BASE_URL,API_KEY,MODEL}`。也可用设置页写入（立即生效）。

### 日志

| 变量 | 默认 | 说明 |
|---|---|---|
| `DBMETA_LOG_FORMAT` | json | `json`（一行一个 JSON）/ `text` |
| `DBMETA_LOG_LEVEL` | INFO | DEBUG/INFO/WARNING/ERROR |
| `DBMETA_LOG_FILE` | — | 额外写文件（JSON lines） |
| `DBMETA_LOG_SENSITIVE` | — | 追加敏感关键词（逗号分隔） |

日志字段：`ts` `level` `logger` `msg` `request_id` `user` `ip` `action` `resource` `status` `duration_ms`。密码/Key/token 等一律 `***`。

### 审计

审计落 `/data/audit.db`（SQLite）。查询：

```bash
curl -s -b cookies 'https://host/api/audit?action=chat.ask&limit=50'
curl -s -b cookies 'https://host/api/audit/export' -o audit.csv
```

保留期：可定期调用 `audit.purge(older_than_days=90)`（或直接删旧行）。

## 备份

需要备份的内容（容器内）：

| 路径 | 内容 | 重要性 |
|---|---|---|
| `/data/.env.runtime` | LLM Key 等配置 | 高 |
| `/data/connections.json` | 数据库连接（含密码） | 高 |
| `/data/mcp.json` | MCP 服务配置 | 中 |
| `/data/chat.db` | 会话/消息/轨迹/记忆 | 中 |
| `/data/audit.db` | 审计日志 | 中（合规要求则高） |
| `/reports/*.md` | 体检报告 | 中 |

```bash
docker run --rm -v dbmeta-reports-config:/data -v $PWD:/backup alpine \
  tar czf /backup/dbmeta-config.tgz -C /data .
```

## 监控建议

- `GET /api/health` → 存活
- `GET /api/doctor` → DB/LLM 可用性（含 LLM TCP 可达性）
- 采集 `http.request` 日志的 `duration_ms` → P95 延迟
- 审计中 `status != ok` 的条目 → 失败面
- 容器磁盘：报告与 SQLite 增长

## 常见故障

| 症状 | 原因 | 处理 |
|---|---|---|
| 设置页保存 `Permission denied: '/data/.env.runtime'` | 卷属主不对 | `docker run --rm -v <cfg>:/v alpine chown -R 10001:0 /v` |
| doctor: `LLM 服务不可达 (host:port)` | 出口/代理/防火墙 | 检查容器到 provider 的连通性 |
| 体检报 `402` | 余额不足 | 充值或换 provider |
| 体检报 `429` | 限流 | 换 provider（路由会自动降级） |
| 问库回答夹英文 | 推理模型思考在 reasoning_content | 已兜底；可换非推理模型 |
| 问库 `Connection error` | 容器到 provider 网络不通 | 同上 |
| MCP 挂载失败 | server 命令/参数错 | 设置页「测试连接」看报错 |

## 升级

```bash
git pull && pip install -e ".[web]"   # 或走 Jenkins pipeline
```
数据库结构变更（会话/记忆/审计表）为**幂等建表 + 自动迁移**，升级无需手工处理。
