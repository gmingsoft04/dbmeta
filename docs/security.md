# 安全模型

dbmeta 的定位是**只读**数据库分析工具。安全边界围绕三件事：**只读、密钥不外泄、行为可追溯**。

## 1. 只读边界

### 应用侧

- 全部数据库访问只经 `adapters/` 与 `tools.py`，SQL 由代码生成，不接受用户拼接的写语句
- 用户/模型自由发起的 SQL 必须过 `sqlguard.check()`：

| 规则 | 说明 |
|---|---|
| 只允许 `SELECT/SHOW/EXPLAIN/DESC/WITH` | 其它一律拒绝 |
| 拒绝多语句 | `;` 分隔的多条 SQL 拒绝 |
| 拒绝 `INTO OUTFILE/DUMPFILE` | 文件外写 |
| 拒绝 `FOR UPDATE` / `FOR SHARE` / `LOCK IN SHARE MODE` | 加锁写 |
| 拒绝睡眠/压测函数 | `pg_sleep` / `sleep` / `benchmark` |
| `WITH` 内拒绝写操作 | PG 可写 CTE |
| 自动补 `LIMIT 200` | 防全表搬运 |
| 标识符白名单 | 库名/表名 `^[a-zA-Z_][a-zA-Z0-9_]*$` |

- 数据库账号应使用**只读账号**（应用侧守卫是第二道防线，不是唯一防线）

### MCP server 侧

`dbmeta-mcp` 暴露的也是这 5 个只读工具，守卫同样生效。

### 外部 MCP server

挂载的外部 server 由服务端进程执行，**不受 sqlguard 保护** → 只挂载可信来源。

## 2. 认证、角色与会话

| 项 | 做法 |
|---|---|
| 认证 | 多用户（SQLite 用户库 `users.db`）；密码 **PBKDF2-HMAC-SHA256**（200k 轮、每用户随机盐），校验用常量时间比较 |
| 角色 | `admin` / `editor` / `viewer`（权限矩阵见 [api.md](api.md)）；LLM Key、MCP 配置、邀请码的**读和写**均仅 admin；viewer 看不到数据库密码 |
| 首次启动 | 把 `DBMETA_AUTH_USER/PASSWORD` 导入为 admin，之后以用户库为准（env 密码不再生效） |
| 暴力破解 | 登录失败 0.3s 延时 + 审计记录；注册接口的邀请码错误按客户端 IP 限流（见 2.1） |
| Session | `HttpOnly` + `SameSite=Lax` cookie，有效期 `DBMETA_SESSION_DAYS` |
| 密钥 | `DBMETA_SECRET_KEY` 签 session；**生产必须改**（默认值仅供本地） |
| 关闭认证 | `DBMETA_AUTH_ENABLED=0` —— 仅限本地/受信网络 |
| 客户端 IP | 前置反代时取 `X-Real-IP`，否则取 `X-Forwarded-For` **最后一段**（我方 nginx 追加的真实对端）；首段可被客户端伪造，不采用 |

### 2.1 自助注册与邀请码

- **默认关闭**。开启：设置页「注册与邀请」，或 `POST /api/settings` 写 `registration_enabled=1`。
- **注册方式** `registration_mode`：
  - `invite`（**默认**）—— 必须凭有效邀请码；没有有效邀请码时无人能注册。
  - `open` —— 任何能访问本系统的人都能直接注册。**仅在受信网络内使用**，并把 `default_role` 设为 `viewer`。
- **邀请码不可猜**：码值一律由系统用 CSPRNG 生成（`secrets`），**不提供手填或修改码值的接口** —— 人起的字符串（如 `TEAM-2026`）会被字典/规律猜中。
  字母表 30 个符号（去掉易混淆的 `0/O/1/I/L/U`），20 位 → 30²⁰ ≈ 2⁹⁸ ≈ 3×10²⁹ 种可能；即使每秒猜 1000 次，期望也需要 10¹⁸ 年量级。
- **一次一码**：每个邀请码默认只能用一次（`max_uses` 可调 1-1000）；可随时停用（立即失效、不可恢复）；「校验并消耗邀请码 + 建用户」在**同一事务**内完成，注册失败不扣次数、并发下不会被超用。
- **纵深防御**：同一客户端 IP 邀请码错误 10 次 → 10 分钟内注册接口返回 429。这只用于减少噪音；**不可猜的保证来自熵，不是限流**（限流键依赖反代头，直连时可伪造）。
- **审计不落码值**：审计日志所有登录角色可读，所以邀请码相关审计只记数量 / 备注 / 邀请码 id。码值明文存于 `users.db`（管理员需要随时复制分发）—— 请保护好该文件与 admin 账号。
- 用户名 2-32 位字母/数字/`_`/`.`/`-`，密码 ≥ 6 位；注册成功即登录，并记审计 `user.register`。

## 3. 密钥与敏感数据

| 场景 | 处理 |
|---|---|
| LLM Key / MCP token | 存运行时配置 / `mcp.json`（**不进 git**）；`GET /api/settings`、`GET /api/mcp/*` 的读和写都仅 admin |
| 数据库密码 | 存 `connections.json`（**不进 git**）；`GET /api/connections` 对 viewer 把 `password` 脱敏为 `******`，admin / editor 可读 |
| 邀请码 | 明文存 `users.db`（admin 需随时复制分发）；相关接口仅 admin；审计与日志都不记码值 |
| 日志 | `password/api_key/token/secret/authorization/cookie` 等键的值一律 `***`（含嵌套与字符串内嵌） |
| 审计详情 | 落库前同样脱敏（设置类审计只记键名，不记值） |
| 仓库 | `.env.runtime` / `connections.json` / `mcp.json` / `chat.db` / `audit.db` 已在 `.gitignore` |
| 请求头 | `Authorization` 不出现在日志；审计记录不记密码字段 |

> 历史上曾有一次 `connections.json`（含本地 DB 密码）被误提交，已在 Git 历史中删除该文件并加入 `.gitignore`；如涉及真实凭据，请轮换。

## 4. 可追溯性

- **结构化日志**：每条带 `request_id`（响应头 `X-Request-ID` 回传，可贯穿前端→后端→LLM→DB），并带用户/IP/动作/状态/耗时
- **审计日志**：关键动作全留痕（登录成败与越权访问、用户增删改与自助注册、密码变更与重置令牌、邀请码生成/停用、连接增删改与测试、设置变更、MCP 增删、体检生成、问库对话含 SQL、任务取消/失败）
- **会话留痕**：问库对话的消息、SQL、ReAct 轨迹持久化，可回看模型"为什么这么答"

审计查询：`GET /api/audit`，导出：`GET /api/audit/export`（CSV）。

## 5. 网络暴露

- 生产建议置于内网或反向代理之后；本项目不自带 TLS
- 反向代理需支持 SSE（`proxy_buffering off`），否则流式会被缓冲
- 部署脚本已处理上游重复 `Date` 头问题（应用侧去掉多余 Date）

## 6. 已知限制（诚实声明）

| 限制 | 影响 | 缓解 |
|---|---|---|
| 多用户共享数据 | 连接 / 报告 / 会话 / 记忆库对所有登录角色可见，没有按用户的数据隔离 | 用角色控制「能做什么」；需要数据隔离时按环境分实例部署 |
| 登录接口没有按 IP 锁定 | 仅 0.3s 延时，可被低速撞库 | 强密码 + 反代层限流（如 nginx `limit_req` / fail2ban） |
| 注册限流依赖反代头 | 直连应用时可伪造 `X-Real-IP` / `X-Forwarded-For` 绕过 | 应用只经反代对外暴露；防猜主要靠邀请码的熵 |
| 邀请码明文存储 | 能读 `users.db` 或拿到 admin，即可得到全部未用邀请码 | 一次一码 + 用完/泄露随手停用；`users.db` 文件权限与备份加密 |
| 外部 MCP 返回值进 LLM 上下文 | 提示注入风险 | 只挂载可信 server |
| `GET /api/settings` 返回明文 Key | 管理员可见 | 网络隔离 + 审计访问 |
| 审计无签名/防篡改 | 管理员可改库 | 需要合规时用外部日志系统 |
| 开发服务器（Flask dev server） | 并发/稳定性有限 | 生产换 gunicorn/uwsgi（见 operations.md） |

## 7. 报告责任边界

dbmeta 输出的是**基于元数据的分析与建议**，不是结论保证：
- 僵尸表判定依赖 `update_time` 是否被引擎上报；引擎不上报时报告里会明确区分「引擎未报告」与「确实陈旧」
- 行数是估算值（`information_schema` / `reltuples`），容量为近似值
- 建议需人工复核后再执行；工具本身不执行任何写操作
