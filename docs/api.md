# HTTP API 参考

基址：`/api`（Web UI 同源）。除白名单外均需登录（session cookie `dbmeta_session`），并按角色鉴权（见「认证」）。
所有响应带 `X-Request-ID` 头（可用 `X-Request-ID` 请求头指定，便于全链路追踪）。

白名单（免登录）：`/api/health` `/api/login` `/api/logout` `/api/me` `/api/reset-password` `/api/registration` `/api/register`

## 认证

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/login` | `{"username","password"}` → session cookie + 角色；失败 401 并记审计 |
| POST | `/api/logout` | 清除 session |
| GET | `/api/me` | 当前登录态、用户名、角色 |
| POST | `/api/me/password` | 本人改密：`{"old_password","new_password"}`（所有登录角色可用） |
| POST | `/api/reset-password` | 忘记密码：`{"token","new_password"}`；令牌由管理员生成，一次性、30 分钟有效 |

多用户存于 SQLite 用户库（`DBMETA_RUNTIME_ENV` 同目录的 `users.db`）；密码为 PBKDF2-HMAC-SHA256（200k 轮、随机盐）。
首次启动把环境变量 `DBMETA_AUTH_USER/PASSWORD` 导入为 **admin**，之后以用户库为准。

**角色与权限**

| 角色 | 权限 |
|---|---|
| `admin` | 全部：用户管理、系统设置（LLM Key / MCP / 邀请码）、连接、对话、体检、只读接口 |
| `editor` | 问库对话 / 体检 / 报告 / 连接配置；**不能**管理用户、系统设置、MCP、邀请码 |
| `viewer` | 只读：仪表板 / 报告 / 审计查看；连接列表里的数据库密码脱敏为 `******` |

鉴权规则：未列出的 `GET` 默认所有登录角色可读；写操作与敏感读取（`/api/users`、`/api/settings`、`/api/mcp/*`、`/api/invite-codes*`）仅 `admin`。越权 → 403 `FORBIDDEN`。

环境变量：`DBMETA_AUTH_USER` / `DBMETA_AUTH_PASSWORD` / `DBMETA_AUTH_ENABLED=0`(关闭) / `DBMETA_SECRET_KEY` / `DBMETA_SESSION_DAYS`

## 用户管理（admin）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/users` | 用户列表 + 角色枚举 |
| POST | `/api/users` | 新建：`{"username","password","role","must_change_pwd"?}` |
| PUT | `/api/users/<username>` | 修改：`{"role"?,"enabled"?,"password"?,"must_change_pwd"?}`（不能降级/禁用/删除自己；至少保留一个启用的 admin） |
| DELETE | `/api/users/<username>` | 删除 |
| POST | `/api/users/<username>/reset-token` | 生成一次性重置令牌（30 分钟） → `{"token","expires_in"}` |

命令行（与 Web 共用同一用户库）：`dbmeta user list` · `dbmeta user add <用户名> [--role viewer|editor|admin] [--password ...]` · `dbmeta user passwd <用户名> <密码>` · `dbmeta user reset-token <用户名>`

## 自助注册与邀请码

由运行时配置控制（设置页「注册与邀请」，或 `POST /api/settings`）：

| 配置键 | 含义 |
|---|---|
| `registration_enabled` | `1`/`true` 开启自助注册；留空/删除 = 关闭（**默认关闭**） |
| `registration_mode` | `invite`（**默认**，必须凭有效邀请码）/ `open`（任何能访问的人都能直接注册） |
| `default_role` | 注册用户的默认角色，默认 `viewer` |

| 方法 | 路径 | 角色 | 说明 |
|---|---|---|---|
| GET | `/api/registration` | 公开 | `{enabled, mode, invite_required, default_role}`；登录页/邀请页据此显示入口 |
| POST | `/api/register` | 公开 | `{"username","password","invite_code"?}`；成功即登录。用户名 2-32 位字母/数字/`_`/`.`/`-`，密码 ≥6 位 |
| GET | `/api/invite-codes` | admin | `{codes:[…], active:<有效数>}` |
| POST | `/api/invite-codes` | admin | 批量生成：`{"count":1-100,"max_uses":1-1000,"note"?}` → `{codes:[…]}` |
| PUT | `/api/invite-codes/<code>` | admin | 仅改备注：`{"note"}`（**码值不可改、不可手填**） |
| DELETE | `/api/invite-codes/<code>` | admin | 停用（立即失效、不可恢复，记录保留） |

邀请码由系统用 CSPRNG 生成，形如 `XXXXX-XXXXX-XXXXX-XXXXX`（20 位、30 符号字母表 ≈ 98 bit 熵），默认一次性；输入时大小写、连字符、空格不敏感。
「校验并消耗邀请码 + 创建用户」在同一事务内完成：注册失败不扣次数，同一邀请码不会被超用。
同一客户端 IP 邀请码错误 10 次后，10 分钟内 `/api/register` 返回 429（仅 `invite` 模式）。

## 元数据

| 方法 | 路径 | 参数 | 说明 |
|---|---|---|---|
| GET | `/api/databases` | `conn`, `db_type` | 业务库清单 |
| GET | `/api/databases/<db>/tables` | `conn`, `limit` | 表清单 |
| GET | `/api/doctor` | `conn` | DB/LLM 连通性体检（LLM 含 TCP 可达性探测） |
| GET | `/api/health` | — | 版本与存活 |

## 体检报告

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/report` | `{"database","conn","strategy","provider","no_save","output"}`；strategy: parallel/sequential/plan_execute |
| GET | `/api/reports` | 报告列表（含来源实例） |
| GET | `/api/reports/<filename>` | 报告结构化内容 |

## 问库对话

### 同步（简单调用）

```
POST /api/chat
{"question":"哪个库最大?","conn":"<id>","database":"mydb","mode":"agent","history":[...],"session_id":"..."}
→ {"ok":true,"answer":"…","sql":"…","rows":[…],"columns":[…],"row_count_total":N,
   "tool_calls_count":N,"trajectory":[…],"session_id":"…"}
```
`mode`：`agent`（默认，ReAct 工具型）| `sql`（单条 SQL 流程）

### 流式 + 取消（推荐）

```
POST /api/chat/start
{"question":"…","conn":"…","database":"…","history":[…]}
→ {"task_id":"<12位>"}

GET  /api/chat/stream/<task_id>?idx=0      (text/event-stream)
→ data: {"type":"progress","msg":"▶ 第1轮…"}
→ data: {"type":"progress","msg":"✓ 工具 list_tables: …"}
→ data: {"type":"result"/"done", …}
→ data: {"type":"cancelled"} | {"type":"error","error":"…"}

POST /api/chat/cancel/<task_id>  → {"ok":true}
```

事件流每 15s 发送心跳 `: ping`，防代理断连。

### 会话

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/chat/sessions` | 会话列表 |
| GET | `/api/chat/sessions/<id>` | 会话详情（含消息、SQL、轨迹） |
| DELETE | `/api/chat/sessions/<id>` | 删除会话及消息 |

## 配置（admin）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/settings` | 读取运行时配置（**含明文 Key；读写均仅 admin**） |
| POST | `/api/settings` | 保存配置；**留空=清除该键**；保存后立即生效并记审计（只记键名） |
| POST | `/api/llm/models` | 实时拉取 provider 模型列表：`{"provider","base_url?","api_key?"}` |

## 连接管理

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/connections` | 连接列表（所有角色可读；`viewer` 看到的 `password` 脱敏为 `******`） |
| POST | `/api/connections` | 新增/更新（admin / editor）：`{"id?","name","db_type","host","port","user","password","database?"}` |
| POST | `/api/connections/test` | 连通测试（不落库；admin / editor） |
| DELETE | `/api/connections/<id>` | 删除（admin / editor） |

## MCP 服务（admin）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/mcp/servers` | 列表（`env` 可能含第三方 token，**仅 admin**） |
| POST | `/api/mcp/servers` | 新增/更新：`{"id?","name","command","args","env","enabled"}` |
| POST | `/api/mcp/servers/test` | 真实握手并列出工具 |
| DELETE | `/api/mcp/servers/<id>` | 删除 |

## 审计

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/audit` | 查询：`action` / `user` / `since`(unix 秒) / `limit` / `offset` → `{entries,total,limit,offset}` |
| GET | `/api/audit/export` | CSV 导出（`Content-Disposition: attachment`） |

审计动作枚举：`auth.login`（含 denied）、`auth.denied`（越权访问）、`user.create` / `user.update` / `user.delete`、`user.register`（含 denied：邀请码错误、限流）、`password.change` / `password.reset_token` / `password.reset`、`invite.generate` / `invite.update` / `invite.revoke`、`connection.upsert` / `connection.delete` / `connection.test`、`settings.update`、`mcp.upsert` / `mcp.delete`、`memory.delete` / `memory.clear`、`report.generate`、`chat.ask`、`chat.task`（含 cancelled/error）。

审计可被所有登录角色查看，因此**不记录任何秘密**：设置类只记键名，邀请码类只记数量/备注/邀请码 id，不记码值。

## 错误约定

```json
{"error": "人类可读信息", "code": "BAD_REQUEST|UNAUTHORIZED|SQL_REJECTED|CHAT_FAILED|REPORT_FAILED|DB_UNAVAILABLE"}
```

- 参数/校验错 → 400
- 未登录 → 401
- 已登录但角色无权限 → 403（`FORBIDDEN`）；注册关闭 / 邀请码无效 → 403
- 触发限流（注册接口邀请码错误过多） → 429
- DB 不可达 → 503（`DB_UNAVAILABLE`）
- 只读守卫拦截 → 400（`SQL_REJECTED`）
- 其它 → 500
