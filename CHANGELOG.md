# Changelog

本项目演进记录（Keep a Changelog 风格）。

## [0.13.2] - 2026-11-28

### 开源 0→1 准备

- **仓库脱敏**：CHANGELOG / pyproject / 前端占位符 / 测试 fixture 中的公司域名与内网 IP 全部清除
  （测试改用 RFC5737 TEST-NET 文档地址）；`egg-info` 确认不入库
- **Dockerfile 镜像源全参数化**：`PY_BASE` / `NPM_REGISTRY` / `APT_MIRROR` / `PIP_INDEX_URL` 默认值
  对公网用户友好（官方 python:3.12-slim / pypi.org），内网 CI 经 `--build-arg` 注入内网源——开源用户
  构建零内网依赖，内网构建行为不变
- **发布管道** `scripts/oss_publish.py`：从 git HEAD 导出 → 排除内网文件（Jenkinsfile* 等）→ 敏感模式
  扫描必须归零（域名/内网 IP/凭证引用）→ 生成**全新单提交历史**推 GitHub（不携带内部仓库任何历史）
- **开源治理文件**：`CLA.md`（提交即签署）、`TRADEMARKS.md`（名称使用政策，保护官方版可识别性）、
  `docs/security-advisories.md`（第一篇真实安全公告 DBMETA-SA-0001：0.12.0 敏感配置读取越权 →
  0.13.0 修复，公开响应时间线）
- **文档站**：mkdocs-material 配置 + `.github/workflows/docs.yml`（GitHub Pages，开源侧自动部署）
- README：英文 TL;DR、安全公告入口、**Open-core 承诺**段（开源版永远完整可用）
- 内部运行手册 `OSS_LAUNCH.md`（不随开源仓库发布）：GitHub 建仓 / topics / Pages / CLA Assistant /
  公告渠道清单

## [0.13.1] - 2026-11-28

### 工程与开源准备

- 修正 `LICENSE` 版权行（此前误用 agent-base 项目的持有者名）。
- 前端「真实渲染」冒烟检查进仓库与 CI：`npm run check:ssr`（`webui/scripts/ssr-check.mjs`）。Vue SSR 真渲染设置页 / 登录页 / 邀请页，并在真实组件实例里驱动页面自己的数据加载与操作函数，断言渲染结果与页面状态；**任何 Vue / Element Plus 运行时告警都算失败**。背景：只搜 bundle 里的文案字符串 ≠ 页面能渲染（App.vue 曾被构建脚本覆盖而未被发现）。
- 接入点：GitHub Actions `frontend` job 新增 ssr render check；Dockerfile 前端构建阶段新增 `RUN npm run check:ssr`（渲染失败 → 镜像构建失败，Jenkins/GH Actions 的镜像构建都会经过）。
- 文档：`development.md` 补前端测试约定与常用命令。

## [0.13.0] - 2026-11-28

### 安全修复

- **敏感配置的读取权限收紧**（RBAC 上线时遗漏，「GET 默认所有角色可读」导致）：`GET /api/settings`（LLM API Key 等全部运行时配置）与 `GET /api/mcp/servers`（env 含第三方 token）此前任何登录角色都能读取，现**仅 admin**；`GET /api/connections` 对 viewer 把数据库密码脱敏为 `******`（admin / editor 不变）。开启自助注册后，新注册的普通用户无法导出任何密钥。
- **邀请码改为不可猜**：0.12.0 的邀请码是手填的固定字符串，可被字典 / 规律猜中且不限使用次数。现改为系统随机生成（见下）。配置键 `invite_code` **已移除、不再生效**。

### 新增

- **邀请码管理**（设置页「注册与邀请」）：批量生成（单次 1-100 个，每个可用次数 1-1000，默认一次一码）、备注（分配给谁）、复制邀请链接（`/webui/invite?code=…`，对方打开后邀请码自动带入）、按状态筛选（有效 / 已用完 / 已停用）、停用。码值形如 `XXXXX-XXXXX-XXXXX-XXXXX`（CSPRNG，30 符号字母表 20 位 ≈ 98 bit 熵），**不提供手填或修改码值**。
- **注册方式** `registration_mode`：`invite`（默认，必须凭有效邀请码）/ `open`（任何能访问的人可直接注册）。开启注册后默认是更安全的邀请码模式。
- 「校验并消耗邀请码 + 创建用户」在同一事务内完成：注册失败不扣次数，并发下同一邀请码不会被超用；邀请码输入对大小写 / 连字符 / 空格不敏感。
- 注册接口防爆破：同一客户端 IP 邀请码错误 10 次后，10 分钟内返回 429（纵深防御；不可猜的保证来自邀请码的熵）。
- 审计新增 `invite.generate` / `invite.update` / `invite.revoke`；`user.register` 记录注册方式与邀请码 id，**不记录码值**（审计对所有登录角色可读）。
- 真实客户端 IP：前置反代时，审计与日志记录 `X-Real-IP`（或 `X-Forwarded-For` 最后一段）而不是代理地址；登录 / 注册审计的「用户」列记真实用户名（此前记为 anonymous）。

### 修复

- **测试竞态（自 0.7.0 起潜伏，Jenkins #100 偶发暴露）**：问库任务测试在后台线程结束前就返回；monkeypatch 还原后孤儿线程调用真实的 `ask_agent`，LLM 连接失败的收尾审计落进**后续测试**的临时审计库，导致 `test_audit_purge` 偶发失败。现在任务线程命名 `chat-<tid>` 并存入任务字典，测试收尾 `join` 等线程真正退出（相关用例连跑 8 遍稳定通过）。
- 设置页：LLM 卡片的「保存」此前提交整个表单，会把尚未保存的注册开关一并写回（可能意外关闭注册）；现只提交 LLM 字段。
- `el-link` 的 `:underline="false"` 改为 `underline="never"`（Element Plus 3.0 将移除旧写法）。
- 文档：`docs/security.md`、`docs/api.md` 同步到多用户 / 注册 / 邀请码的现状（此前仍写「单账号模型」）；修正 `api.md` 中 `/api/reports/<filename>` 的乱码字符。

### 破坏性变更

- 运行时配置 `invite_code` 不再生效，请改用「设置 → 注册与邀请 → 生成邀请码」。

### 回归

- `tests/test_unit_registration.py`（19 例：注册方式 / 邀请码生成-消耗-停用 / 防爆破 / 真实 IP）、`tests/test_unit_users_rbac.py` 新增敏感配置读取权限 2 例；全量 293 passed。
- 前端：SSR 真实渲染 + 驱动页面真实函数 61 项断言（设置页 / 登录页注册面板 / 邀请页 / 路由守卫），运行时告警 0。

## [0.12.0] - 2026-11-27

### 新增
- **邀请页** `/webui/invite`（公开）：系统介绍、三大能力、三步注册引导（创建账号 → 登录 → 问库/体检）；注册开启时显示「立即注册」按钮（可带邀请码 `/invite?code=XXX` 自动预填），关闭时提示联系管理员；已登录用户也可查看（分享场景不强制跳走）
- **自助注册**（登录页「没有账号？注册」面板）：用户名/密码/确认 + 可选邀请码，注册成功自动登录
- **注册开关由配置文件控制**：运行时配置 `registration_enabled`（默认关闭）/ `default_role`（注册用户默认角色，默认 viewer）/ `invite_code`（可选邀请码，非空则注册必须提供）；设置页新增「注册与邀请」卡片（开关 / 默认角色 / 邀请码 / 一键复制邀请链接）
- API：`GET /api/registration`（公开，登录页/邀请页据此显示入口）、`POST /api/register`（公开，开关关闭返回 403；邀请码常量时间比较；用户名 2-32 位；审计 `user.register`）
- 回归：`tests/test_unit_registration.py`（6 例：默认关闭 / 开启注册+默认角色 / 邀请码 / 用户名密码校验 / 重复用户名 / 认证关闭时注册不可用）

## [0.11.0] - 2026-11-27

### 新增
- **多用户与角色权限（RBAC）**：`dbmeta/users.py`（SQLite 用户库，PBKDF2 密码哈希）；三种角色 —— `admin`（全部 + 用户管理 + 系统设置）/ `editor`（对话、体检、连接配置）/ `viewer`（只读：仪表板、报告、审计查看）。API 守卫按「方法 + 路径前缀」判定角色，越权返回 403 并记审计 `auth.denied`；前端菜单/按钮按角色隐藏（viewer 不能发起对话与体检、看不到设置与用户管理）
- **首次启动自动迁移**：用户库为空时把环境变量 `DBMETA_AUTH_USER/PASSWORD` 导入为 admin —— 线上现有登录不中断；之后以用户库为准（`/data/users.db` 持久化）
- **个人修改密码**：`POST /api/me/password`（校验旧密码），右上角用户下拉「修改密码」
- **忘记密码**：管理员在「用户管理」为用户生成一次性重置令牌（30 分钟有效，仅存 sha256），用户在登录页「忘记密码」用令牌设置新密码 —— `POST /api/users/<name>/reset-token`、`POST /api/reset-password`。无邮件服务场景下的安全替代方案
- **用户管理页**（admin）：创建/编辑角色/启用禁用/重置密码/生成重置令牌/删除；保护：不能删除/禁用自己、不能降低自己的管理员角色、至少保留一个启用的管理员
- **首次登录强制改密**：管理员创建/重置后的用户登录时弹窗强制修改密码（`must_change_pwd`）
- **CLI 用户管理**：`dbmeta user list|add|passwd|reset-token`（服务器端忘记密码的兜底手段）
- 回归：`tests/test_unit_users_rbac.py`（13 例：bootstrap/登录/角色守卫/禁用/自我保护/改密/令牌重置/一次性/哈希）

### 修复
- App.vue 补记忆库/审计日志导航菜单项（此前路由存在但菜单未渲染，用户反馈后修复）

## [0.10.0] - 2026-11-27

### 新增
- **审计日志界面**：新页面 — 按动作/用户过滤、分页、详情弹窗（JSON 查看）、CSV 导出（`GET /api/audit/export`）
- **记忆库界面**：新页面 — 按连接/关键词过滤、查看（含向量化状态）、单条删除、一键清空
- **记忆管理 API**：`GET /api/memories`（列表+关键词过滤）、`DELETE /api/memories/<id>`、`POST /api/memories/clear`（按连接清空，均记审计）
- **体检策略 Plan-Execute 上界面**：新建体检对话框增加「Plan-Execute (规划式)」选项
- 回归：`tests/test_unit_memory_api.py`（5 例：列表/过滤/删除/清空/参数校验）

## [0.9.0] - 2026-11-27

### 新增
- **上下文压缩（滚动摘要）**：未摘要覆盖的近期消息达到阈值（10 条）时，自动把旧消息压缩为一份滚动摘要（`sessions.summary` / `summary_upto`），新提问只需携带「摘要 + 最近 6 条」— 长会话不再丢上下文也不爆 token；压缩失败静默退化（不影响对话）
- **语义检索记忆**：`dbmeta/memory.py` — 记忆写入时可选向量化（ollama `/api/embed`，默认 `qwen3-embedding:0.6b`，不可用自动退化关键词检索），检索时关键词命中 + 向量余弦混合评分取 top-N 注入 system prompt
- 回归：`tests/test_unit_compaction_memory.py`（13 例：compact 合并/降级、摘要读写、记忆嵌入往返、混合检索排序、提取失败静默）

## [0.8.1] - 2026-11-27

### 修复
- **zhipu 默认模型过时**：`glm-4-plus` 不在 Coding Plan 套餐内（实测 1113 余额错误）→ 改为套餐内实测可用的 `glm-5.3-flash`（快、省 token、适合 agent 多轮；`glm-5.4` 可在设置页选择）
- **推理模型空回答**：`llm_call`（问库对话/体检/记忆提取共用入口）缺 `reasoning_content` 兜底与 `<think>` 剥离 — glm-5.3-flash 等思考型模型返回空 `content` 导致回答为空（与 agent_core.router 同款修复，复用其 `_extract_content` 避免重复实现）
- `.env.example` 的 `ZHIPU_MODEL` 同步
- 回归：`tests/test_unit_orchestrator.py` 补 2 例（reasoning_content 兜底 + `<think>` 剥离、zhipu 默认模型断言）

## [未发布]

### 新增
- **docker compose 演示环境**：`docker-compose.yml` 一键拉起 dbmeta + MySQL 8 + PostgreSQL 16 + Ollama，附演示种子数据（`demo/seed.sql` / `demo/seed_pg.sql`，预置僵尸表/无主键表/大表/索引偏重等典型问题），`docker compose up -d` 后开 http://localhost:8080 即见效果
- **GitHub Actions CI**：lint（ruff）/ 测试矩阵（Python 3.10-3.13）/ 前端构建 / Docker 镜像构建 / 可选 LLM provider 冒烟（配 `DEEPSEEK_API_KEY` secret 时启用）
- **开源治理文件**：`CONTRIBUTING.md`（开发与 PR 规范）、`CODE_OF_CONDUCT.md`、`SECURITY.md`（漏洞私下报告通道与支持版本）、Issue 模板（bug/feature）、PR 模板
- **`.env.example` 校正**：对齐代码默认端点（智谱 Coding Plan / DeepSeek / MiniMax / Ollama），删除已废弃配置项，补充日志与运行时配置说明
- 回归：`tests/test_unit_open_source.py`（6 例：compose/CI/模板/种子数据/文档齐备/`.env.example` 与代码默认不漂移）

## [0.8.0] - 2026-11-26

### 新增
- **结构化日志** `dbmeta/logging_setup.py`：JSON lines（一行一个 JSON）/ 文本两种格式，每条带 `request_id`（响应头 `X-Request-ID` 回传，可贯穿前端→后端→LLM→DB）、用户、IP、动作、资源、状态、耗时；`DBMETA_LOG_FORMAT/LEVEL/FILE/SENSITIVE` 配置
- **敏感信息全链路脱敏**：`password/api_key/token/secret/authorization/cookie` 等键（嵌套结构与字符串内嵌 `password=xxx` 形式）在日志与审计中一律替换为 `***`
- **审计日志** `dbmeta/audit.py`：落 SQLite（`/data/audit.db`），留痕动作 —— 登录成败、连接增删改/连通测试、运行时配置变更（只记键名）、MCP 服务增删、体检生成、问库对话（含 SQL）、任务取消/失败；支持按动作/用户/时间查询与 CSV 导出（`GET /api/audit`、`/api/audit/export`），审计写入失败不影响主流程
- **文档**：`README.md` 重写（技术栈/能力/快速开始/文档索引）+ 新增 `docs/`（quickstart / architecture / agent / mcp / api / operations / security / development）
- 回归：`tests/test_unit_logging_audit.py`（9 例：脱敏/JSON 格式/审计读写/导出/失败不抛）+ `tests/test_unit_audit_api.py`（8 例：查询/导出/request-id/登录失败留痕/密钥不入审计）

### 修复
- 认证关闭时审计记录会话用户名（而非统一 anonymous），提升可追溯性
- 后台任务线程无 Flask app context 导致审计写入报错（改为启动前捕获 user/IP/request_id）

## [0.7.0] - 2026-11-22 — feat/stream-plan-memory 分支

### 新增
- **SSE 流式 + 取消**：`POST /api/chat/start` 启动后台任务 → `GET /api/chat/stream/<tid>` 实时推送进度事件（每轮思考/工具调用）→ 完成时回传完整结果；`POST /api/chat/cancel/<tid>` 中途取消（ReAct 每轮开始前检查，已取消状态落库）。前端问库对话接入 SSE：实时进度滚动显示 + 取消按钮 + 完成自动收结果。15s 心跳防代理断连
- **plan_execute 规划策略**：体检策略新增 `plan_execute` — planner 按快照拆 2-4 个子任务（assignee 分派给专家）→ 专家并行执行（工具型）→ aggregator 汇总最终报告；planner/aggregator 角色加入 experts.yaml；planner 缺失/拆解解析失败自动退化 parallel；`_parse_plan` 容忍 JSON/```json``` 包裹/文本嵌入
- **跨会话记忆**：chatstore 新增 `memories` 表；agent 对话成功后 LLM 自动提取长期事实（库名/表名/用途/结论）落库；新提问按连接检索最近 20 条注入 system prompt（"已知背景"）；对话页/体检均受益
- 回归：`tests/test_unit_chat_tasks.py`（6 例：任务创建/SSE 事件/取消/参数校验）、`tests/test_unit_plan_execute.py`（7 例：解析/全流程/退化/未知 assignee 过滤）、chatstore 记忆读写测试

### 说明
- SSE 为 NDJSON-in-SSE 混合（`data: {json}` 事件），取消粒度为 ReAct 每轮开始前；弱模型（qwen3:0.6b）planner 输出不可解析时按设计退化 parallel（实测 ✓），换 M3.1/glm-5.x 可正常拆解

## [0.6.0] - 2026-11-22

### 新增
- **MCP 客户端：问库对话与体检专家可挂载外部 MCP 工具**
  - `dbmeta/mcp_client.py`：零依赖 stdio MCP 客户端（启动子进程 → initialize → tools/list → tools/call → 关闭），请求写入串行化防多线程交错，响应按 id 匹配跳过通知行，超时可控
  - 工具命名空间 `mcp_{server}_{tool}`（防与内置只读工具/其它 server 冲突）；单个 server 挂载失败只跳过，不影响对话/体检
  - 设置页新增「MCP 工具服务」卡片：增删改 / 启停 / **测试连接**（真实握手并列出该 server 的工具）
  - 配置持久化 `mcp.json`（与连接配置同目录 → 容器 `/data`，重建不丢）
  - 体检专家同样可用 MCP 工具（并行专家共享同一份工具集与 MCP 客户端，不重复起子进程）
  - 回归：`tests/test_unit_mcp_client.py`（9 例，真子进程）+ `tests/test_unit_mcp_api.py`（4 例）；新增 `tests/fake_mcp_server.py` 测试用假 server

### 修复
- 推理模型回答夹杂英文思考片段 → 最终答案要求纯中文

## [0.5.0] - 2026-11-22

### 新增
- **问库对话「Agent 轨迹」可视化**：agent 模式的助手消息可展开查看完整 ReAct 轨迹（每轮思考内容/工具名/调用参数/结果预览，带轮次徽标与折叠样式）；轨迹随会话持久化（messages 表新增 `trajectory` JSON 列，旧库自动迁移），刷新/重启后仍可查看
- **体检专家接入工具**：experts.yaml 支持 `tools:` 字段 — 声明的专家升级为 ReAct 工具型 agent（快照仍喂入提示词，专家可自主调工具深挖；无 adapter 时自动退回一次性 LLM）。容量/新鲜度/结构 3 专家分别授权相应只读工具；实测 MiniMax-M3.1-Flash 单次体检自主调用工具 38 次
- **agent 薄内核** `dbmeta/agent_core/`（移植自本地 ai-agent-template，适配 dbmeta）：
  - `ToolRegistry`：`@tool` 装饰器 + 函数签名→JSON Schema 自动生成 + 类型强制 + 错误包装（~200 行）
  - `LLMRouter`：多 provider 按优先级 fallback（复用 `orchestrator.get_provider`，含 Key 校验/内置端点）；推理模型（GLM-5.x/MiniMax-M 系列/deepseek-v 系列）自动 temperature=0；支持 `extra_body` 透传（如 reasoning_effort）
  - `Agent`：ReAct 循环（思考→调工具→结果回灌→再思考，max_iterations + 强制总结 + trajectory 留痕）
- **只读工具集** `dbmeta/agent_tools.py`：list_databases / list_tables / table_detail / find_stale_tables / run_sql（经 sqlguard 只读守卫，自动 LIMIT）注册为 LLM 工具
- **问库对话升级为工具型 agent**：`POST /api/chat` 新增 `mode:"agent"`（默认），模型自主选择工具取数后再回答；`mode:"sql"` 保留原单 SQL 流程
- **MCP server** `dbmeta/mcp_server.py`（零依赖 stdio JSON-RPC）：把 5 个只读工具暴露为 MCP 服务，任何 MCP 客户端可挂载；入口 `dbmeta-mcp`，支持 `--conn <连接名/id>`（复用设置页的连接管理）与 `--database`
- 回归：`tests/test_unit_agent_core.py`（12 例）、`tests/test_unit_mcp_server.py`（7 例）、`tests/test_unit_expert_tools.py`（6 例）、`tests/test_unit_llm_models.py`（4 例）+ minimax 默认值 1 例

### 修复
- **推理模型输出为空**（MiniMax-M3.1 实测）：思考型模型把内容放 `reasoning_content` 而 `content` 为空 → router 增加 reasoning_content 兜底 + `<think>` 标签剥离，体检报告不再缺专家结论

### 说明
- 2023-2024 形态的 ReAct + function-calling 薄内核（~600 行，零新依赖）；MCP 采用 2024-11 协议子集（initialize/tools/list/tools/call），暂不含 resources/prompts

## [0.4.2] - 2026-11-18

### 新增
- **MiniMax provider**（TokenPlanMax 订阅）：OpenAI 兼容端点 `https://api.minimaxi.com/v1`，默认模型 `MiniMax-M2`；`MINIMAX_BASE_URL/MINIMAX_API_KEY/MINIMAX_MODEL` 环境变量
- **模型列表在线拉取**：`POST /api/llm/models` 按 provider 实时调服务商 `/models` 接口；设置页每个 provider 一行「Key + 模型下拉（可搜索/可手输）+ 刷新」，切换默认 provider 时自动拉取 — 订阅会员（智谱 Coding Plan / MiniMax TokenPlanMax）不再需要手敲模型名
- 回归：`tests/test_unit_llm_models.py`（4 例，mock OpenAI 客户端）+ minimax 默认值 1 例

### 修复
- 智谱默认端点改为 Coding Plan（`/api/coding/paas/v4`）
- **API Key 混入中文时请求头编码崩溃**（`'ascii' codec can't encode '\uff1a'`）：Key 进 `Authorization` 头前校验非 ASCII 可打印字符，早失败并给出人话提示；设置页 Key 输入框加提示

## [0.4.1] - 2026-10-24

### 新增
- **问库对话会话持久化**：SQLite（标准库零依赖）存 `/data/chat.db`（随配置卷持久化，容器重建不丢）；`GET/DELETE /api/chat/sessions[/<id>]` 会话列表/详情/删除；`POST /api/chat` 接受 `session_id`，问题与回答（含 SQL/行数）自动落库；前端会话侧栏（新建/切换/删除，标题取首问）
- 回归：`tests/test_unit_chatstore.py`（6 例）

### 修复
- **设置页保存把 LLM 配置"打回原形"**（本地聊天报 Connection error 的根因）：旧版设置页预填 ollama 默认值（`localhost:11434`），保存后 `OLLAMA_BASE_URL` 成为显式配置，`auto` 模式下唯一入选 → 连不上即失败
  - 设置页 ollama 字段不再预填；保存语义改为**留空=清除**（文件与环境变量同步删除）
  - **doctor 增加 LLM 连通性探测**（TCP 2s）：解析成功≠服务可达，配置错误立刻现形
  - 回归：`tests/test_unit_runtime_env.py` 补 2 例（保存/清除语义）

## [0.4.0] - 2026-10-24

### 新增
- **问库对话（只读 Text-to-SQL）** — 从"体检工具"升级为"对话式数据库专家"
  - `POST /api/chat`：自然语言提问 → LLM 生成 SQL → 只读校验 → 执行 → 失败自动带错误修正（最多 2 次）→ LLM 汇总中文回答；支持指定连接/目标库，带最近 4 轮追问上下文
  - 新增 `dbmeta.sqlguard` 只读守卫：仅放行单条 SELECT/SHOW/EXPLAIN/DESC/WITH，拒绝 DML/DDL/多语句/INTO OUTFILE/FOR UPDATE/睡眠函数，SELECT 自动补 `LIMIT 200` 防全表搬运
  - 新增 `dbmeta.chat`：元数据上下文（业务库清单 + 当前库表清单含行数/大小/注释）喂给 LLM，结果集截断（50 行 / 20K 字符）防上下文爆炸
  - 前端新增「问库对话」页：实例/库下拉选择、聊天气泡、SQL 可折叠查看、行数标注、Enter 发送
  - 回归：`tests/test_unit_sqlguard.py`（40 例：放行/拒绝/LIMIT 补全）+ `tests/test_unit_chat.py`（10 例：正常/重试/守卫终止/上下文/截断，mock LLM 无网络）

### 修复
- **线上设置页保存报 `[Errno 13] Permission denied: '/data/.env.runtime'`**：docker 卷默认 root 属主，容器内应用以 uid 10001 运行 → Jenkinsfile Deploy 建卷后统一 `chown -R 10001:0`（`/reports` 写报告同样受益）
- **`src/dbmeta/__init__.py` 带 UTF-8 BOM**：PowerShell `Set-Content -Encoding UTF8` 写版本号时引入，本地 ruff 容忍、CI `ruff format --check` 拒绝 → 改无 BOM 写入
- **CI 公网依赖全部消除**（B机公网出口 10/17 后中断的适配）：apt/pip 源切内部镜像站（走内部服务网络），git clone 经 `--add-host` 走局域网 GitLab

## [0.3.1] - 2026-10-24

### 新增
- **多 MySQL / 多 PostgreSQL 实例支持（连接管理器）**（此前只支持单 MySQL 或单 PostgreSQL）
  - 后端：`GET/POST /api/connections`、`DELETE /api/connections/<id>`、`POST /api/connections/test`（连通性测试）；连接配置存 `connections.json`（与运行时配置同目录，容器内随 `/data` 配置卷持久化，重建不丢）
  - 适配器：`get_adapter(config=...)` 支持显式连接参数注入，优先级 config > 环境变量 > 默认值；不传 config 时行为与旧版完全一致（`MYSQL_*`/`PG_*` 环境变量）
  - 贯通：`tools.list_databases/list_tables/table_detail/find_stale_tables` 与 `pipeline.collect_snapshot/health_check` 新增 `adapter` 参数；`write_report` 新增 `connection`（报告头写 `**连接**: 名称`）
  - Web 路由：`/api/databases`、`/api/databases/<db>/tables`、`/api/report`、`/api/doctor` 支持 `conn=<id>` 按所选实例取数；`/api/reports` 列表新增 `connection` 字段（从报告头解析）
  - 前端：设置页新增「数据库连接」管理卡（新增/编辑/删除/连通测试）；仪表盘与新建体检对话框增加实例下拉，库清单/表清单/体检均按当前所选实例执行；报告历史新增「实例」列
  - 回归：新增 `tests/test_unit_connections.py`（CRUD/参数校验/适配器 config 注入/报告头解析共 14 例）

## [0.3.0] - 2026-10-17

### 新增
- **登录 / 退出功能**（前后端完整闭环）
  - 后端：`POST /api/login`、`POST /api/logout`、`GET /api/me`；`before_request` 守卫拦截全部 `/api/*`
  - 前端：`LoginView.vue` 登录页 + `auth.js` 全局登录态 + 路由 `beforeEach` 守卫（未登录跳 `/login?redirect=...`）
  - 顶栏用户下拉菜单（显示当前用户 + 退出登录，带二次确认）
  - session cookie 认证（`dbmeta_session`，HttpOnly + SameSite=Lax，默认 7 天）
- 认证环境变量：`DBMETA_AUTH_USER` / `DBMETA_AUTH_PASSWORD` / `DBMETA_AUTH_ENABLED` / `DBMETA_SECRET_KEY` / `DBMETA_SESSION_DAYS`
- 密码比较用 `secrets.compare_digest`（常量时间），失败登录有 0.3s 延时 + 日志

### 修复
- **容器内一键体检必然报 `FileNotFoundError: .../site-packages/dbmeta/experts.yaml`**（线上现象：报告页弹 `API: [Errno 2] No such file or directory`）
  - 根因：`pipeline._EXPERTS_PATH` 只按 `Path(__file__).parent` 找，而 `pyproject.toml` 的 `[tool.setuptools.package-data]` 没列 `experts.yaml` → `pip install .` 装进 site-packages 后该文件缺失（源码树 `/app/src/dbmeta/experts.yaml` 在，但代码不看那里）；本地跑源码树所以一直正常
  - 修复：`package-data` 补 `experts.yaml`；新增 `pipeline._experts_path()`（`DBMETA_EXPERTS_YAML` > 包内同目录 > 源码树/`/app/src` 回退）+ `load_experts` 明确报错
  - 回归：新增 `tests/test_unit_reports_meta.py`（含「pyproject 必须声明 package-data」的守卫）
- **报告列表永远空白（本地「看不到检测记录」真因）**：`ReportListView.vue` 把 `GET /api/reports` 的整个响应体（`{reports, reports_dir}`）当成数组赋给 `reports`，`el-table :data` 拿到对象 → 一行都不渲染；报告文件其实一直在 `reports/`
  - 修复：`reports.value = r.reports || []`（与 `loadDatabases()` 的 `r.databases` 写法一致）
- **报告列表库名被截断**：`_parse_db_from_filename` 用 `stem.split("_", 2)[1]`，含下划线的库名一律截断（`ma20_stock` → `ma20`、`agent_base` → `agent`）
  - 修复：改按 `^dbmeta_(.+)_\d{8}_\d{6}$` 取整段库名
- **报告列表排序按文件名而非时间**：`sorted(..., reverse=True)` 会把新报告排到列表末尾，看起来像「报告没生成」→ 改为按 `st_mtime` 倒序
- **本地（Windows）设置页改配置静默不生效**：`RUNTIME_ENV` 默认写死 `/app/.env.runtime`，在 Windows 上被解析成 `C:\app\.env.runtime`（目录不存在），`POST /api/settings` 存进去后 `GET /api/settings` 读不回来
  - 修复：新增 `web._default_runtime_env()`——`DBMETA_RUNTIME_ENV` 显式指定 > 容器内 `/app/.env.runtime`（`/app` 存在）> 项目根 `.env.runtime`；新增 `web.PROJECT_ROOT`
  - `.gitignore` 补 `.env.runtime`（该文件含 API key，不可入库）
  - 回归：新增 `tests/test_unit_runtime_env.py`
- **设置页保存的配置运行时不生效 + 线上报「没有可用的 LLM provider」**
  - 根因 1：`SettingsView.vue` 存的是小写键（`mysql_host` / `deepseek_api_key` …），而代码只读大写环境变量（`MYSQL_HOST` / `DEEPSEEK_API_KEY` …），保存后永远对不上
  - 根因 2：Web 进程从不加载运行时配置文件（`.env` 只有 CLI 加载），容器里也没有任何 LLM key → provider 必然解析失败
  - 根因 3：`get_provider` 要求 `*_BASE_URL` 与 `*_MODEL` 同时显式配置，但设置页对云厂商只能填 API Key，没有 base_url/model 输入
  - 修复：新增 `web.load_runtime_env_into_environ()`（键名统一转大写、跳过空值、不覆盖显式 env），`create_app()` 启动时回灌并打印生效键名；`POST /api/settings` 保存后立即 `os.environ.update` 生效（无需重启）；`orchestrator` 内置各 provider 默认 `*_BASE_URL`/`*_MODEL`（仅显式点名 provider 时套用，`auto` 不静默挑 ollama）；`/api/doctor` 的 LLM 检测改用 `LLM_PROVIDER`（与体检实际用的 provider 一致）
  - 部署：Jenkinsfile 新增 `dbmeta-reports-config` 卷挂 `/data` + `DBMETA_RUNTIME_ENV=/data/.env.runtime`，设置页写入的配置（含 LLM key）容器重建不丢
  - 回归：`tests/test_unit_runtime_env.py` 补 3 例（大写归一 / 不覆盖显式 env / 跳过空值）；`tests/test_unit_orchestrator.py` 补 2 例（显式 provider 套默认 url/model、auto 不静默选 ollama）
- **Windows 控制台打印 `▶` 直接崩进程（`'gbk' codec can't encode character '\u25b6'`）**：cp936 控制台无该字符 → `UnicodeEncodeError` 打断启动横幅/报告输出；重定向到文件时内容还会按 GBK 落盘，与 Linux 不一致
  - 修复：新增 `dbmeta._utf8.use_utf8_stdio()`——把 Windows 控制台代码页切到 65001（`SetConsoleOutputCP/SetConsoleCP`）并把 `stdout/stderr` 重配为 UTF-8（`errors="replace"`，幂等）
  - 入口接入：`dbmeta._entrypoint.run()`（CLI）、`dbmeta.web.run()`（Web）、`cli.main()`（`python -m dbmeta.cli`）
  - 移除 `cli.py` 里针对 rich 的逐调用 GBK 兜底猴补丁（统一由 UTF-8 标准流解决，不再逐个 print 打补丁）
  - 回归：新增 `tests/test_unit_utf8_stdio.py`
- **SPA 深链 404**：`/webui/dashboard`、`/webui/login` 等前端路由硬刷新时 404 → `/webui/<path>` 未命中文件时 fallback 到 `index.html`
- axios 401 统一处理：非登录页自动跳登录页并带 `redirect`，登录页则提示「用户名或密码错误」
- **`/api/databases/<db>/tables` 在 MySQL 上必然 1064 语法错误**：SQL 里 `table_rows AS rows` —— `ROWS`（及 `TABLES`）在 MySQL 8 是保留字，别名必须加反引号
  - 修复：`list_tables_sql`/`list_databases_sql` 的保留字别名加反引号（PG 不受影响，故本地永远测不出）
  - 回归：新增 `tests/test_unit_mysql_sql.py` 扫描全部 MySQL SQL，禁止裸用保留字别名，并校验占位符/反引号/连接参数
  - 流水线：DB 冒烟新增 `DB-SMOKE-TABLES` 断言（登录后取 `/api/databases/<db>/tables?limit=3`，必须返回非空且 `rows` 为整数）——此前只冒烟 `/api/databases`，所以本 bug 逃过了 CI
- **PostgreSQL 下表清单永远返回 0 表**：`tools.list_tables` 调 `fetchall` 时漏传 `database=`
  - 现象：超管账号下 `ops_agent`（18 张表）`ops_agent_drill`（18）`ops_agent_oss`（17）`planka`（34）全部显示空列表
  - 根因：PG 的 `public` schema 是「库内」概念，不传库名就连到默认库（`PG_DATABASE`，超管 profile 为 `postgres`）→ 在错误的库里扫 `public`
  - 修复：`a.fetchall(sql, args, database=db)`（MySQL 适配器本就忽略该参数，行为不变）；回归测试 `TestListTablesConnectsToRequestedDb`
- **PostgreSQL 表详情永远显示「无索引」**：`indexes_sql` 里 `FROM pg_index i` 与 `JOIN pg_class i` 用了同一个别名
  - 现象：`table_detail('planka','card')` 返回 `indexes: []`（该表有主键索引）
  - 根因：PG 报 `table name "i" specified more than once`；而 `table_detail` 的索引分支把异常吞掉降级为 `[]`，既不报错也不写日志
  - 修复：`pg_class` 改用别名 `ix`（`ix.relname AS index_name`）；新增 `tests/test_unit_postgres_sql.py` 扫描全部 PG SQL，禁止重复表别名，并校验 `index_name` 必须绑定 `pg_class`、schema 限定与标识符转义
- **`size_bytes`/`tables` 被序列化成字符串**：MySQL `SUM()` 返回 `DECIMAL`，Flask `jsonify` 会把它写成 JSON 字符串（`"2080768"`）
  - 修复：`tools._num()` 统一把驱动返回值转 `int`（`list_databases`/`list_tables`/`table_detail`/`find_stale_tables`）
  - 回归：`tests/test_unit_tools.py` 新增 `Decimal`/字符串用例
- **MySQL 查询结果全错（表名/列名变成列名自身）**：`MySQLAdapter` 用 `pymysql` `DictCursor`（行是 dict），而 `BaseAdapter.fetchall` 无条件 `dict(zip(cols, row))` —— 迭代 dict 只得到 key，导致每列被映射成自己的列名
  - 现象：`/api/databases` 返回 `{"database":"name","tables":"tables","size_bytes":"size_bytes"}` 之类的垃圾行
  - 为什么之前没发现：PG 适配器是元组行不受影响；MySQL 此前从未真正连通（线上默认为空配置）
  - 修复：`fetchall` 兼容两种游标（`Mapping` 直接用、否则按 `description` zip），新增 `tests/test_unit_adapters_fetchall.py` 回归测试
  - Jenkins Deploy 冒烟断言同步加强：要求 `databases` 非空且 `size_bytes` 为整数（不再只看键存在）
- **数据库异常不再返回裸 500**：`/api/databases`、`/api/databases/<db>/tables` 改为结构化错误
  - 连接/驱动失败 → `503 {"error": "...", "code": "DB_UNAVAILABLE", "hint": "配置 MYSQL_HOST/MYSQL_PORT/MYSQL_USER/MYSQL_PASSWORD ..."}`
  - 参数非法（`limit` 非整数、`db_type` 不支持）→ `400 {"error": "...", "code": "BAD_REQUEST"}`
  - `/api/report` 失败 payload 增加 `code: REPORT_FAILED`
  - 前端 `DashboardView.load()` 捕获异常并清空列表（配合 axios 拦截器提示）
- 新增 5 个单测覆盖上述错误分支（monkeypatch 适配器，不依赖真实数据库）

### Jenkins
- Deploy stage 支持注入数据库连接：新增 `DB_PROFILE` 参数（`mysql-3306-root` / `mysql-3306-iot` / `mysql-3336-root` / `mysql-3336-ruoyi` / `none`），按 profile 动态绑定对应 Jenkins 凭据
  - 连接口令只存 Jenkins 凭据，`docker run` 仅以 `-e VAR` 传变量名，值不进命令行/日志/git
  - 部署后新增 DB 冒烟断言：登录后调用 `/api/databases`，非 200 即构建失败

### 安全
- `/api/health` 保持免登录（供 Jenkins 健康检查 / 探针使用），其余 API 一律鉴权

## [0.2.0] - 2026-10-17

### 新增
- **Vue 3 Web UI**（`src/dbmeta/webui/`，Element Plus + ECharts）：4 个页面
  - `DashboardView` 概览 / `ReportListView` 报告历史 / `ReportDetailView` 报告详情 / `SettingsView` 运行时配置
- **Flask 后端扩展**（`src/dbmeta/web.py`）：11 条路由 — `/api/health` `/api/doctor` `/api/databases` `/api/databases/<db>/tables` `POST /api/report` `/api/reports` `/api/reports/<name>` `GET|POST /api/settings`，SPA 静态资源 `/webui/*`
- **PostgreSQL 支持**：`adapters/postgres.py`（psycopg2）；CLI 增加 `--db-type mysql|postgres`
- **多阶段 Docker 镜像**：`node:22-alpine` 构建前端 → `python:3.12-slim` 运行；SPA 产物随镜像发布
- `dbmeta-web` 新增 `--host/--port` 参数；`[web]` 可选依赖（flask + flask-cors）

### 修复
- **镜像内不提供前端**：非 editable 安装时 Flask 找不到 `webui/dist` → 新增 `DBMETA_WEBUI_DIST` 环境变量覆盖 + pyproject `package-data` 打包 `webui/dist/**`
- **容器内 apt 源未生效**：TUNA 改写误写在 Jenkins master 上 → 改为在 `docker run` 容器内部用 `sed` 替换 `deb.debian.org`→TUNA，并加 `apt-get -o Acquire::Retries=3`
- Dockerfile 中文注释 mojibake（双重编码）重写
- `.dockerignore` 补充排除 `src/dbmeta/webui/{node_modules,dist}`（防止本地构建用宿主 node_modules 覆盖镜像内 Linux 依赖）
- 版本号统一为 `0.2.0`（`__init__.py` / `pyproject.toml` / `/api/health` 一致，health 改读 `__version__`）

### Jenkins
- 修复后流水线首次全绿：build **#38 = SUCCESS**（ruff + 22 单测 + sdist/wheel + 镜像构建推送 内部镜像仓库 `dbmeta:latest`）
- 冒烟验证：容器启动 `/api/health` 200、`/` 返回真实 SPA（`<div id="app">`）、`/webui/` 200
- **待办**：Deploy(SSH) 阶段需 `remote-ssh` 凭据 + 远程主机信息

## [0.1.0] - 2026-10-17

### 新增
- 从 agent-base/plugins/dbmeta 抽出的独立项目骨架
- 4 个只读工具：`list_databases` / `list_tables` / `table_detail` / `find_stale_tables`
- 内嵌精简编排器（70 行，parallel + sequential，无外部 Agent 框架依赖）
- 3 个内置专家 + 1 个主编（容量/新鲜度/结构/汇总），从 `experts.yaml` 加载
- CLI：`dbmeta doctor` / `dbmeta list` / `dbmeta info` / `dbmeta report` / `dbmeta-web`
- Web UI（可选 Flask 依赖）：`/api/health` / `/` / `POST /api/report`
- 4 个 LLM provider 自动选：智谱/OpenAI/DeepSeek/Ollama
- 报告落盘 `reports/dbmeta_<db>_<ts>.md`
- 11 个单元测试 + 3 个集成测试（需本地 MySQL）
- **GitHub Actions CI**（`.github/workflows/ci.yml`）：lint (ruff) + 单测矩阵 (Python 3.10/3.11/3.12) + 集成测试 (MySQL 8.0/8.4) + sdist/wheel 构建
- **Dependabot** 自动依赖更新（`pip` 生态，周更，PR 上限 5）
- **Jenkins pipeline**（`Jenkinsfile` + `Jenkinsfile.probe`）：三阶段
  1. **Lint+Test+Build** — docker run python:3.12-slim + TUNA 镜像 + git clone 凭据注入 + ruff + pytest + sdist/wheel
  2. **Build&Push Image**（参数 `PUSH_IMAGE=true`）— docker login + pull 预建 + re-tag + push 到内部镜像仓库
  3. **Deploy**（dev + PUSH_IMAGE=true）— docker run dbmeta-dev + smoke test
- **Dockerfile** — python:3.12-slim + TUNA 镜像 + dbmeta install + non-root user + ENTRYPOINT dbmeta
- **`.dockerignore`** — 排除 .git / tests / reports / docs
- **`.gitattributes`** — 强制所有文本文件 LF（防 Groovy CRLF parse + tomllib BOM 错）

### Jenkins 调试过程中发现并修复
- Jenkins master 在 docker 容器里（`/.dockerenv`）— docker daemon 看不见容器内路径
- 没 Python — docker run python:3.12-slim 容器内执行
- 没 Docker Pipeline 插件 — 不用 `agent docker {}`，直接 `sh 'docker run ...'`
- 没 buildx — 不 `docker build`，用现成镜像
- 内网慢/不通默认源 — apt 切清华 TUNA，pip 切清华 PyPI
- 没 root apt — 容器内不需要装 Python，靠 `docker run` 解决
- UTF-8 BOM 致 `tomllib.TOMLDecodeError` — 重写 pyproject.toml 无 BOM + `.gitattributes` 强制 LF
- CRLF 致 Groovy `No such DSL method '?pipeline'` — `.gitattributes` 强制 Jenkinsfile LF

### 修复
- 启动时 pydantic+opentelemetry 噪声（`__main__.py`/`_entrypoint.py` 提前 monkey-patch）
- Windows GBK 终端 UnicodeEncodeError（rich Console.print 编码安全包装）
- `load_experts` 错误遍历 data 顶层（v.setdefault 污染嵌套 dict）
