# 开发指南

## 环境

```bash
git clone <repo> && cd dbmeta
python -m venv .venv && . .venv/Scripts/activate   # Windows
pip install -e ".[dev,web]"

# 前端
cd src/dbmeta/webui && npm install && npm run build
```

## 目录

```
src/dbmeta/
├── adapters/          # 数据库适配层 (MySQL/PostgreSQL)
├── agent_core/        # Agent 薄内核: tool_registry / agent / router
├── agent_tools.py     # 只读工具集 (含 MCP 挂载)
├── audit.py           # 审计 (SQLite)
├── chat.py            # 问库对话 (ReAct + 记忆提取)
├── chatstore.py       # 会话/消息/轨迹/记忆 (SQLite)
├── logging_setup.py   # 结构化日志 + 脱敏
├── mcp_client.py      # MCP 客户端 (stdio)
├── mcp_server.py      # MCP server (stdio)
├── orchestrator.py    # 多专家编排 + provider 路由
├── pipeline.py        # 体检流程
├── plan_execute.py    # plan_execute 策略
├── sqlguard.py        # 只读 SQL 守卫
├── tools.py           # 元数据采集
└── web.py             # Flask 应用 (路由/认证/审计/日志)
```

## 常用命令

```bash
# 后端
python -m pytest -m unit -q        # 单元测试 (不需要 DB/LLM)
python -m pytest -q                # 全量 (含集成, 需要 DB)
python -m ruff check . && python -m ruff format --check .   # 闸门

# 本地跑
python -m dbmeta.web --port 5009
dbmeta report --database agent_base

# 前端
cd src/dbmeta/webui
npm run dev        # 开发服务器 (代理到 5008)
npm run build      # 产物进 src/dbmeta/webui/dist (gitignore)
npm run check:ssr  # 页面真实渲染冒烟 (CI 与镜像构建都会跑; 失败或 Vue 告警 > 0 即非零退出)
```

## 代码规范

- **lint/format**：ruff（`ruff check` + `ruff format`，CI 会卡）
- **行宽**：100；**导入顺序**：ruff isort（`from dbmeta import x as _x` 这类别名用于避免与其它模块名冲突）
- **注释**：解释「为什么」，不复述代码；中文注释与文档一致
- **不要在代码里硬编码**密钥/主机/账号 —— 走环境变量或运行时配置
- **新增能力优先做成 YAML/配置**（专家提示词、provider、连接），代码只做兜底

## 测试约定

- 单元测试放 `tests/test_unit_*.py`，标记 `pytestmark = pytest.mark.unit`（CI 跑 `-m unit`）
- 涉及 LLM/DB 的用 monkeypatch 打桩，**不允许真实网络调用**
- 需要真实子进程时用 `tests/fake_mcp_server.py` 这类辅助脚本
- 新增 Web 路由要覆盖：正常路径 + 权限/参数校验路径
- **前端改动必须过 `npm run check:ssr`**：只搜 bundle 里的文案字符串 ≠ 页面能渲染（本项目吃过亏——菜单被构建脚本覆盖后 bundle 里仍是旧字符串）。脚本在 `webui/scripts/ssr-check.mjs`：Vue SSR 真渲染页面 + 在真实组件实例里驱动页面的加载/操作函数，任何 Vue/Element Plus 运行时告警都算失败。改了页面就往里补断言

## 扩展点速查

| 想加 | 位置 | 备注 |
|---|---|---|
| 数据库类型 | `adapters/` + `get_adapter()` | 继承 `BaseAdapter`，实现 abstract 方法 |
| LLM provider | `orchestrator.get_provider()` 候选表 + `_DEFAULT_BASE_URL/_DEFAULT_MODEL` | 5 行 |
| 专家 | `experts.yaml` | role: executor/editor/planner/aggregator |
| 专家可用工具 | `experts.yaml` 的 `tools:` | 名字须在 `agent_tools` 注册表中 |
| 工具 | `agent_tools.py` 或做成 MCP server | 注册函数即可 |
| 编排策略 | `plan_execute.py` / `orchestrator.py` | 返回 `OrchestratorResult` |
| API | `web.py` | 记得加审计埋点与日志 |

## 调试技巧

- **看结构化日志**：`DBMETA_LOG_FORMAT=text DBMETA_LOG_LEVEL=DEBUG python -m dbmeta.web --port 5009`
- **按 request-id 追链路**：日志与审计都有 `request_id`；响应头 `X-Request-ID` 回传
- **查审计**：`curl -b cookies 'http://127.0.0.1:5009/api/audit?limit=20'`
- **看会话轨迹**：`GET /api/chat/sessions/<id>` → messages[].trajectory
- **前端不生效**：改完前端要 `npm run build`；浏览器再 Ctrl+F5

## 提交与发布

```bash
git checkout -b feat/xxx
# ...开发 + 测试 + 更新 CHANGELOG
git push -u origin feat/xxx
# 合并到 main 后触发 Jenkins deploy (TARGET=deploy)
```

版本号三处同步：`pyproject.toml` / `src/dbmeta/__init__.py` / `webui/src/App.vue` 侧边栏。
