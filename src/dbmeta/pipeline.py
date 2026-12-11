"""
dbmeta.pipeline — 一键体检：采数据 → 调多 Agent 编排器 → 生成报告
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import yaml

from dbmeta.orchestrator import OrchestratorResult, run_parallel, run_sequential
from dbmeta.plan_execute import run_plan_execute
from dbmeta.tools import check_ident, find_stale_tables, list_databases, list_tables

# 内嵌 experts.yaml（与源码同目录；wheel 打包由 pyproject package-data 保证）
_EXPERTS_PATH = Path(__file__).parent / "experts.yaml"


def _experts_path() -> Path:
    """定位 experts.yaml：环境变量 > 包内同目录 > 源码树回退。"""
    env = os.environ.get("DBMETA_EXPERTS_YAML")
    if env:
        return Path(env)
    if _EXPERTS_PATH.exists():  # 正常情况
        return _EXPERTS_PATH
    for cand in (
        Path(__file__).resolve().parents[2] / "src" / "dbmeta" / "experts.yaml",  # 仓库根运行
        Path("/app/src/dbmeta/experts.yaml"),  # 镜像里的源码树
    ):
        if cand.exists():
            return cand
    return _EXPERTS_PATH


def load_experts(path: Path = None) -> dict:
    p = path or _experts_path()
    if not p.exists():
        raise FileNotFoundError(
            f"缺少 experts.yaml（已查找 {p}）；请确认包数据完整或设置 DBMETA_EXPERTS_YAML"
        )
    with open(p, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    experts = data.get("experts", data)  # 兼容无 "experts:" 顶层包裹的旧格式
    for k, v in experts.items():
        if isinstance(v, dict):
            v.setdefault("name", k)
            v.setdefault("role", "executor")
    return experts


def collect_snapshot(database: str, adapter=None) -> dict:
    """采 4 类数据：库清单 / 表清单 / 僵尸表 / Top 表结构。"""
    db = check_ident(database)
    return {
        "database": db,
        "databases": list_databases(adapter=adapter),
        "tables": list_tables(db, limit=50, adapter=adapter),
        "stale": find_stale_tables(db, days=30, adapter=adapter),
    }


def health_check(
    database: str,
    strategy: str = "parallel",
    provider: str = "auto",
    progress=None,
    adapter=None,
    mcp_servers: list[dict] | None = None,
) -> OrchestratorResult:
    """单库体检主入口：采数据 → 跑编排器 → 返回结果。

    Args:
        database: 库名
        strategy: "parallel"（默认）| "sequential"
        provider: LLM provider 名（auto / zhipu / openai / ...）
        progress: 可选回调 fn(msg) 用于实时进度打印
        adapter: 可选, 指定数据库适配器 (连接管理器的多实例支持);
                 缺省时按 DB_TYPE 环境变量创建。声明了 tools 的专家
                 会用它构建工具型 agent。
        mcp_servers: 可选, 外部 MCP server 配置 (设置页 mcp.json);
                      其工具会挂进专家的工具集。
    """
    if progress:
        progress(f"=== 体检 {database} 库 ===")
    snapshot = collect_snapshot(database, adapter=adapter)
    experts = load_experts()
    editor = experts.get("editor")
    if not editor:
        return OrchestratorResult(strategy=strategy, final="[错误] experts.yaml 缺少 editor")

    if strategy == "sequential":
        return run_sequential(
            experts,
            database,
            snapshot,
            editor,
            provider,
            progress,
            adapter=adapter,
            database=database,
            mcp_servers=mcp_servers,
        )
    if strategy == "plan_execute":
        return run_plan_execute(
            experts,
            database,
            snapshot,
            editor,
            provider,
            progress,
            adapter=adapter,
            database=database,
            mcp_servers=mcp_servers,
        )
    return run_parallel(
        experts,
        database,
        snapshot,
        editor,
        provider,
        progress,
        adapter=adapter,
        database=database,
        mcp_servers=mcp_servers,
    )
    return run_parallel(
        experts, database, snapshot, editor, provider, progress, adapter=adapter, database=database
    )


def write_report(
    result: OrchestratorResult,
    database: str,
    output_dir: str | Path = "./reports",
    connection: str | None = None,
) -> Path:
    """把结果写成 markdown 报告，返回文件路径。

    connection: 连接管理器里的连接名 (多实例时区分报告来源), 写入报告头。
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fp = out / f"dbmeta_{database}_{ts}.md"
    conn_line = f"  **连接**: {connection}" if connection else ""
    head = (
        f"# {database} 数据库体检报告\n\n"
        f"**生成时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  "
        f"**策略**: {result.strategy}  **总耗时**: {result.total_elapsed:.1f}s"
        f"{conn_line}\n\n"
    )
    body = "## 专家结论\n\n"
    for r in result.experts:
        body += f"### {r.name}（{r.role}，{r.elapsed:.1f}s，{r.tokens_in + r.tokens_out} tokens）\n\n{r.result}\n\n"
    body += f"## 最终报告\n\n{result.final}\n"
    fp.write_text(head + body, encoding="utf-8")
    return fp
