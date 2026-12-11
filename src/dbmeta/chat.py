"""
dbmeta.chat — 问库对话（Text-to-SQL，只读）

流程:
  元数据上下文(业务库清单 + 当前库表清单) → LLM 生成 SQL → sqlguard 只读校验
  → adapter 执行 → 失败带错误回传 LLM 修正(最多 _MAX_ATTEMPTS 次)
  → LLM 基于结果生成中文回答。

只读边界由 sqlguard 保证; 结果集截断(_MAX_ROWS/_MAX_JSON_CHARS)防爆上下文。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable

from dbmeta import sqlguard
from dbmeta.orchestrator import llm_call
from dbmeta.tools import list_databases, list_tables

_MAX_ROWS = 50
_MAX_CELL = 120
_MAX_JSON_CHARS = 20_000
_MAX_ATTEMPTS = 2
_MAX_HISTORY = 4

_SQL_FENCE = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)

_GEN_SYSTEM = (
    "你是只读数据库分析助手。根据用户问题和元数据上下文，生成一条只读 SQL 查询。\n"
    "规则:\n"
    "1. 只输出一条 SQL 语句，不要任何解释、不要 markdown 代码块之外的内容;\n"
    "2. 只允许 SELECT / SHOW / EXPLAIN，严禁任何写操作;\n"
    "3. 不确定列结构时，可先查 information_schema.columns (PG 也可用 pg_catalog);\n"
    "4. 目标数据库类型: {db_type}。"
)

_ANSWER_SYSTEM = (
    "你是数据库分析助手。根据用户问题、实际执行的 SQL 与查询结果，用中文简洁回答。\n"
    "给出关键数字与结论；结果为空时明确说明；不要复述整个结果集。"
)


def _extract_sql(text: str) -> str:
    """从 LLM 输出中提取 SQL（容忍 ```sql 代码块包裹）。"""
    m = _SQL_FENCE.search(text)
    sql = m.group(1) if m else text
    return sql.strip().strip(";").strip()


def _context(adapter, database: str | None, conn_name: str | None) -> str:
    """给 LLM 的元数据上下文: 实例内业务库 + 当前库表清单(名称/行数/大小/引擎/注释)。"""
    parts = [f"数据库类型: {adapter.name}"]
    if conn_name:
        parts.append(f"连接名称: {conn_name}")
    try:
        meta = list_databases(adapter=adapter)
        names = ", ".join(d["database"] for d in meta["databases"][:50])
        parts.append(f"实例内业务库: {names or '(无)'}")
    except Exception:
        parts.append("实例内业务库: (获取失败)")
    if database:
        try:
            t = list_tables(database, limit=100, adapter=adapter)
            items = []
            for x in t["tables"]:
                desc = f"{x['name']}({x['rows']}行, {x['size']}, {x['engine']}"
                if x.get("comment"):
                    desc += f", 注释:{x['comment']}"
                desc += ")"
                items.append(desc)
            parts.append(f"当前库 {database} 的表:\n" + ";\n".join(items))
        except Exception:
            parts.append(f"当前库 {database} 的表: (获取失败)")
    return "\n".join(parts)


def _history_text(history: list[dict] | None) -> str:
    """最近几轮问答，压成文本供追问参考。history 项形如 {q, a}。"""
    if not history:
        return ""
    items = [
        f"问: {h.get('q', '')}\n答: {str(h.get('a', ''))[:300]}" for h in history[-_MAX_HISTORY:]
    ]
    return "\n\n".join(items)


def _truncate_rows(rows: list[dict]) -> str:
    safe = [
        {k: (str(v)[:_MAX_CELL] if v is not None else None) for k, v in r.items()}
        for r in rows[:_MAX_ROWS]
    ]
    text = json.dumps(safe, ensure_ascii=False, default=str)
    return text[:_MAX_JSON_CHARS]


class ChatCancelled(RuntimeError):
    """用户中途取消了本次对话任务。"""


_AGENT_SYSTEM = (
    "你是数据库智能助手, 通过工具查询真实数据后回答用户问题。\n"
    "要求:\n"
    "1. 先用工具取数 (内置 DB 工具 + 可能挂载的 MCP 扩展工具, 以工具清单为准), "
    "不要凭空编造表名或数字;\n"
    "2. 需要列结构/取值分布时用 run_sql 查 information_schema;\n"
    "3. 拿到数据后再给结论, 用中文, 引用具体数字;\n"
    "4. 只读: 禁止任何写操作;\n"
    "5. 最终答案只用中文 (不要夹杂英文思考过程)。"
)


def ask_agent(
    question: str,
    adapter,
    database: str | None = None,
    conn_name: str | None = None,
    history: list[dict] | None = None,
    provider: str = "auto",
    max_iterations: int = 6,
    progress: Callable | None = None,
    mcp_servers: list[dict] | None = None,
    memories: list[str] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    summary: str | None = None,
) -> dict:
    """工具型 agent 问库 (ReAct 循环): 模型自主选择只读工具 → 执行 → 回答。

    mcp_servers: 外部 MCP server 配置 (设置页 mcp.json), 其工具挂进同一注册表;
                 单个 server 启动失败只跳过, 不影响对话。
    memories:    跨会话长期记忆 (既往事实), 注入 system prompt。
    summary:     上下文压缩后的滚动摘要 (早期对话浓缩), 注入 system prompt。
    is_cancelled: 可选轮询函数, 每轮开始前检查; 返回 True 则抛 ChatCancelled。
    返回 {ok, answer, sql, rows, columns, row_count_total, trajectory, elapsed}。
    """
    from dbmeta.agent_core import Agent, LLMRouter
    from dbmeta.agent_tools import build_tool_registry, mount_mcp_tools

    t0 = time.time()
    registry = build_tool_registry(adapter, database)
    clients, mcp_failed = mount_mcp_tools(registry, mcp_servers or [])
    if mcp_failed and progress:
        progress(f"  ⚠ MCP 服务挂载失败: {', '.join(mcp_failed)}", error=True)

    system_prompt = _AGENT_SYSTEM
    if memories:
        system_prompt += "\n\n已知背景 (来自历史对话, 优先采信):\n- " + "\n- ".join(memories[:20])
    if summary:
        system_prompt += "\n\n此前对话摘要:\n" + summary[:2000]

    try:
        router = LLMRouter(provider=provider)
        agent = Agent(
            router=router,
            registry=registry,
            system_prompt=system_prompt,
            enabled_tools=registry.list_tools(),
            max_iterations=max_iterations,
            progress=progress,
        )
        hist = [
            {"role": m.get("role"), "content": str(m.get("content") or "")}
            for m in (history or [])[-6:]
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]

        def _check_cancel():
            if is_cancelled is not None and is_cancelled():
                raise ChatCancelled("用户已取消")

        _check_cancel()
        result = agent.run(question, history=hist)
    finally:
        for cl in clients:
            cl.close()

    # 从 trajectory 里回捞最后一次 run_sql 的结果 (前端展示用)
    sql = None
    rows: list[dict] = []
    columns: list[str] = []
    row_count = 0
    for step in result["trajectory"]:
        if step.get("role") == "tool" and step.get("name") == "run_sql":
            try:
                payload = json.loads(step.get("result_preview") or "{}")
            except ValueError:
                payload = {}
            if payload.get("sql"):
                sql = payload["sql"]
                rows = payload.get("rows") or []
                columns = payload.get("columns") or []
                row_count = payload.get("row_count") or len(rows)

    return {
        "ok": True,
        "answer": result["result"] or "(模型返回为空)",
        "sql": sql,
        "rows": rows[:50],
        "columns": columns,
        "row_count_total": row_count,
        "tool_calls_count": result.get("tool_calls_count", 0),
        "trajectory": result.get("trajectory", []),
        "elapsed": round(time.time() - t0, 1),
    }


def ask(
    question: str,
    adapter,
    database: str | None = None,
    conn_name: str | None = None,
    history: list[dict] | None = None,
    provider: str = "auto",
    max_limit: int = sqlguard._MAX_LIMIT,
    progress: Callable | None = None,
) -> dict:
    """问库对话主入口。返回 {ok, answer, sql, rows, columns, row_count_total, attempts, elapsed}。"""
    t0 = time.time()
    ctx = _context(adapter, database, conn_name)
    gen_system = _GEN_SYSTEM.format(db_type=adapter.name) + f"\n\n可用元数据:\n{ctx}"
    hist = _history_text(history)

    sql: str | None = None
    rows: list[dict] | None = None
    error: str | None = None
    attempts: list[dict] = []

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        user = f"用户问题: {question}"
        if hist:
            user += f"\n\n对话历史:\n{hist}"
        if error:
            user += (
                f"\n\n上一次生成的 SQL 执行失败:\n{sql}\n错误: {error}\n"
                "请修正 SQL，只输出修正后的 SQL。"
            )
        content, _usage = llm_call(
            system=gen_system, user=user, provider=provider, max_tokens=2000, temperature=0.1
        )
        sql = _extract_sql(content)
        if progress:
            progress(f"  ▶ 生成的 SQL (第{attempt}次): {sql[:200]}")
        try:
            sql = sqlguard.check(sql, max_limit=max_limit)
        except sqlguard.SQLRejected:
            raise
        try:
            rows = adapter.fetchall(sql, (), database=database)
            error = None
            break
        except Exception as e:
            error = str(e)[:300]
            attempts.append({"sql": sql, "error": error})
            if progress:
                progress(f"  ✗ SQL 执行失败 (第{attempt}次): {error}", error=True)

    if rows is None:
        return {
            "ok": False,
            "answer": f"生成/执行 SQL 失败: {error}",
            "sql": sql,
            "rows": [],
            "columns": [],
            "row_count_total": 0,
            "attempts": attempts,
            "elapsed": round(time.time() - t0, 1),
        }

    columns = list(rows[0].keys()) if rows else []
    answer_user = (
        f"用户问题: {question}\n执行的 SQL:\n{sql}\n"
        f"查询结果 (共 {len(rows)} 行, 最多展示 {_MAX_ROWS} 行 JSON):\n{_truncate_rows(rows)}"
    )
    answer, _ = llm_call(
        system=_ANSWER_SYSTEM, user=answer_user, provider=provider, max_tokens=2000, temperature=0.3
    )
    return {
        "ok": True,
        "answer": answer.strip() or "(模型返回为空)",
        "sql": sql,
        "rows": rows[:_MAX_ROWS],
        "columns": columns,
        "row_count_total": len(rows),
        "attempts": attempts,
        "elapsed": round(time.time() - t0, 1),
    }


# ===== 跨会话记忆: 事实提取 =====

_EXTRACT_SYSTEM = (
    "从用户与助手的问答中提取值得长期记住的数据库事实"
    "（库名/表名/业务用途/规模/结论/注意事项）。"
    '只输出 JSON 字符串数组（如 ["fact1", "fact2"]），无值得记住的内容则输出 []。'
)


def extract_memories(question: str, answer: str, provider: str = "auto") -> list[str]:
    """从一问一答中提取长期事实; 失败静默返回 [] (记忆是增值功能, 不应拖垮主流程)。"""
    try:
        content, _ = llm_call(
            system=_EXTRACT_SYSTEM,
            user=f"问题: {question}\n回答: {answer[:2000]}",
            provider=provider,
            max_tokens=500,
            temperature=0.0,
        )
        text = content.strip()
        m = re.search(r"\[.*\]", text, re.DOTALL)
        if not m:
            return []
        data = json.loads(m.group(0))
        if isinstance(data, list):
            return [str(x)[:200] for x in data if str(x).strip()][:10]
    except Exception:
        return []
    return []


# ===== 上下文压缩 (滚动摘要) =====

_COMPACT_SYSTEM = (
    "你是对话摘要器。把此前对话摘要与一批新消息压缩成一份简洁的对话摘要 (不超过 400 字), "
    "必须保留: 涉及的库名/表名/关键数字/结论/未决事项。只输出摘要文本。"
)


def compact(
    previous_summary: str,
    messages: list[dict],
    provider: str = "auto",
) -> str:
    """把此前摘要 + 一批新消息压缩为新摘要; LLM 失败时退回旧摘要 (压缩失败不阻断)。"""
    lines = []
    for m in messages:
        role = "问" if m.get("role") == "user" else "答"
        lines.append(f"[{role}] {str(m.get('content'))[:300]}")
    user = f"此前摘要:\n{previous_summary or '(无)'}\n\n新消息:\n" + "\n".join(lines)
    try:
        content, _ = llm_call(
            system=_COMPACT_SYSTEM, user=user, provider=provider, max_tokens=800, temperature=0.1
        )
        text = content.strip()
        return text or previous_summary or ""
    except Exception:
        return previous_summary or ""
