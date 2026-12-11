# 贡献指南

感谢参与 dbmeta！本项目定位是**只读**数据库 AI Agent，欢迎提交 bug 报告、功能建议、文档改进与代码 PR。

## 开发环境

```bash
git clone <repo> && cd dbmeta
python -m venv .venv && . .venv/Scripts/activate   # Windows
pip install -e ".[dev,web]"

cd src/dbmeta/webui && npm install && npm run build
```

详见 [docs/development.md](docs/development.md)。

## 提交前必做

```bash
python -m ruff check .          # 必须无输出
python -m ruff format --check . # 必须通过
python -m pytest -m unit -q     # 单元测试全绿（不需要 DB/LLM）
```

若改了前端：`cd src/dbmeta/webui && npm run build`（产物不入库，但本地调试需要）。

## PR 规范

1. **一个 PR 做一件事**（功能 / 修复 / 文档 / 重构分开）
2. **补测试**：新逻辑要有单测；涉及 LLM/DB 的用 monkeypatch 打桩，**不允许真实网络调用**
3. **更新 CHANGELOG**：在 `[未发布]` 段落里加条目
4. **版本号三处同步**（仅在发版时改）：`pyproject.toml` / `src/dbmeta/__init__.py` / `webui/src/App.vue`
5. **写清动机**：PR 描述里说明「为什么需要」，而不只是「改了什么」

## 代码风格

- ruff 格式化（行宽 100，导入顺序由 ruff isort 管理）
- 注释解释「为什么」，不复述代码；中英文与既有代码保持一致
- **不硬编码**密钥/主机/账号 —— 走环境变量或运行时配置
- **新增能力优先做成配置**（专家提示词放 `experts.yaml`，provider 放候选表，连接放设置页）

## 安全相关

发现安全问题**不要**开公开 Issue，见 [SECURITY.md](SECURITY.md)。

## 行为准则

参与即同意 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## 许可

提交的代码以 MIT 许可开源（见 [LICENSE](LICENSE)）。

## 许可与签署

- 提交 PR 请使用 `git commit -s`（Signed-off-by），即视为同意 [CLA.md](CLA.md) 的个体贡献者条款
- 本项目 MIT 开源；你的贡献将以同一许可随项目分发
- 发现安全漏洞请勿公开 Issue，走 [SECURITY.md](SECURITY.md) 私下报告；已修复问题的公开记录见
  [docs/security-advisories.md](docs/security-advisories.md)
