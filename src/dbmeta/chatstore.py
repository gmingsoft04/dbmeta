"""
dbmeta.chatstore — 问库对话持久化（SQLite 标准库, 零依赖）

存储位置由 web 注入 (RUNTIME_ENV 同目录: 容器 /data/chat.db, 随配置卷持久化)。
表结构:
  sessions(id, title, conn_id, conn_name, database, created_at, updated_at)
  messages(id, session_id, role, content, sql, row_count, created_at)
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path

_lock = threading.Lock()
_resolver: callable | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  conn_id TEXT,
  conn_name TEXT,
  database TEXT,
  summary TEXT,
  summary_upto INTEGER,
  created_at REAL,
  updated_at REAL
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  sql TEXT,
  row_count INTEGER,
  trajectory TEXT,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conn_id TEXT,
  database TEXT,
  content TEXT NOT NULL,
  embedding TEXT,
  source_session TEXT,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_memories_conn ON memories(conn_id);
"""


def set_resolver(fn: callable) -> None:
    """注入 db 路径解析函数 (web 启动时: RUNTIME_ENV.parent / chat.db)。"""
    global _resolver
    _resolver = fn


def _db_path() -> Path:
    if _resolver is not None:
        return Path(_resolver())
    return Path(os.environ.get("DBMETA_CHAT_DB", "chat.db"))


def _migrate(c: sqlite3.Connection) -> None:
    """旧库升级: 补列 (已存在则忽略)。"""
    for stmt in (
        "ALTER TABLE messages ADD COLUMN trajectory TEXT",
        "ALTER TABLE sessions ADD COLUMN summary TEXT",
        "ALTER TABLE sessions ADD COLUMN summary_upto INTEGER",
        "ALTER TABLE memories ADD COLUMN embedding TEXT",
    ):
        try:
            c.execute(stmt)
        except sqlite3.OperationalError:
            pass  # 列已存在


def _conn() -> sqlite3.Connection:
    p = _db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    _migrate(c)
    return c


def init() -> None:
    """建表 + 迁移 (幂等)。"""
    with _lock:
        c = _conn()
        c.close()


def _row(r) -> dict:
    return dict(r) if r is not None else None


def create_session(
    title: str,
    conn_id: str | None = None,
    conn_name: str | None = None,
    database: str | None = None,
) -> dict:
    sid = uuid.uuid4().hex[:12]
    now = time.time()
    with _lock:
        c = _conn()
        try:
            c.execute(
                "INSERT INTO sessions(id,title,conn_id,conn_name,database,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (sid, title[:60], conn_id, conn_name, database, now, now),
            )
            c.commit()
        finally:
            c.close()
    return {"id": sid, "title": title[:60], "created_at": now}


def add_message(
    session_id: str,
    role: str,
    content: str,
    sql: str | None = None,
    row_count: int | None = None,
    trajectory: list[dict] | None = None,
) -> None:
    now = time.time()
    traj_json = json.dumps(trajectory, ensure_ascii=False, default=str) if trajectory else None
    with _lock:
        c = _conn()
        try:
            c.execute(
                "INSERT INTO messages(session_id,role,content,sql,row_count,trajectory,created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (session_id, role, content, sql, row_count, traj_json, now),
            )
            c.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, session_id))
            c.commit()
        finally:
            c.close()


def list_sessions(limit: int = 100) -> list[dict]:
    with _lock:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()


def get_session(session_id: str) -> dict | None:
    with _lock:
        c = _conn()
        try:
            s = c.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if s is None:
                return None
            msgs = c.execute(
                "SELECT id,role,content,sql,row_count,trajectory,created_at FROM messages"
                " WHERE session_id=? ORDER BY id",
                (session_id,),
            ).fetchall()
            out = []
            for m in msgs:
                d = dict(m)
                if d.get("trajectory"):
                    try:
                        d["trajectory"] = json.loads(d["trajectory"])
                    except ValueError:
                        d["trajectory"] = None
                out.append(d)
            return {**dict(s), "messages": out}
        finally:
            c.close()


# ===== 上下文压缩 (滚动摘要) =====


def set_summary(session_id: str, summary: str, upto_id: int) -> None:
    """保存滚动摘要及其覆盖到的最后一条消息 id。"""
    now = time.time()
    with _lock:
        c = _conn()
        try:
            c.execute(
                "UPDATE sessions SET summary=?, summary_upto=?, updated_at=? WHERE id=?",
                (summary, upto_id, now, session_id),
            )
            c.commit()
        finally:
            c.close()


def get_summary_state(session_id: str) -> dict:
    """返回 {summary, summary_upto} (未压缩过则为空/0)。"""
    with _lock:
        c = _conn()
        try:
            s = c.execute(
                "SELECT summary, summary_upto FROM sessions WHERE id=?", (session_id,)
            ).fetchone()
            return {
                "summary": (s["summary"] if s else None) or "",
                "upto": (s["summary_upto"] if s else None) or 0,
            }
        finally:
            c.close()


# ===== 跨会话记忆 =====


def delete_session(session_id: str) -> bool:
    with _lock:
        c = _conn()
        try:
            cur = c.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            c.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
            c.commit()
            return cur.rowcount > 0
        finally:
            c.close()


# ===== 跨会话记忆 =====


def add_memories(
    conn_id: str | None,
    facts: list[str],
    database: str | None = None,
    source_session: str | None = None,
    embeddings: list | None = None,
) -> int:
    """存入长期事实, 返回写入条数。embeddings 与 facts 一一对应 (可为 None)。"""
    if not facts:
        return 0
    now = time.time()
    with _lock:
        c = _conn()
        try:
            rows = []
            for i, f in enumerate(facts):
                emb = None
                if embeddings and i < len(embeddings) and embeddings[i]:
                    emb = json.dumps(embeddings[i])
                rows.append((conn_id, database, str(f)[:300], emb, source_session, now))
            c.executemany(
                "INSERT INTO memories(conn_id,database,content,embedding,source_session,created_at)"
                " VALUES(?,?,?,?,?,?)",
                rows,
            )
            c.commit()
        finally:
            c.close()
    return len(facts)


def get_memories(
    conn_id: str | None = None, database: str | None = None, limit: int = 20
) -> list[dict]:
    """取最近记忆 (优先匹配连接, 其次不限连接)。"""
    with _lock:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT id,conn_id,database,content,created_at FROM memories"
                " WHERE conn_id=? OR conn_id IS NULL"
                " ORDER BY created_at DESC LIMIT ?",
                (conn_id, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if d.get("database") and database and d["database"] != database:
                    continue
                out.append(d)
            return out[:limit]
        finally:
            c.close()


def list_memories(
    conn_id: str | None = None,
    database: str | None = None,
    q: str | None = None,
    limit: int = 500,
) -> list[dict]:
    """管理用记忆清单 (含 id 供删除); q 为内容关键词过滤。"""
    with _lock:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT id,conn_id,database,content,created_at FROM memories"
                " WHERE conn_id=? OR conn_id IS NULL OR ? IS NULL"
                " ORDER BY created_at DESC LIMIT ?",
                (conn_id, conn_id, limit),
            ).fetchall()
        finally:
            c.close()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("database") and database and d["database"] != database:
            continue
        if q and q.lower() not in (d.get("content") or "").lower():
            continue
        d["time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d["created_at"]))
        out.append(d)
    return out[:limit]


def delete_memory(mem_id: int) -> bool:
    with _lock:
        c = _conn()
        try:
            cur = c.execute("DELETE FROM memories WHERE id=?", (mem_id,))
            c.commit()
            return cur.rowcount > 0
        finally:
            c.close()


def clear_memories(conn_id: str | None = None) -> int:
    """清空指定连接 (或全部) 的记忆, 返回删除条数。"""
    with _lock:
        c = _conn()
        try:
            if conn_id:
                cur = c.execute("DELETE FROM memories WHERE conn_id=?", (conn_id,))
            else:
                cur = c.execute("DELETE FROM memories")
            c.commit()
            return cur.rowcount
        finally:
            c.close()


def search_memories(
    terms: list[str],
    query_embedding: list | None = None,
    conn_id: str | None = None,
    database: str | None = None,
    limit: int = 8,
) -> list[dict]:
    """检索记忆: 关键词命中 + (可选)向量余弦 + 时效微加权, 返回按分数倒序的 top-N。"""
    with _lock:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT id,conn_id,database,content,embedding,created_at FROM memories"
                " WHERE conn_id=? OR conn_id IS NULL OR ? IS NULL"
                " ORDER BY created_at DESC LIMIT 500",
                (conn_id, conn_id),
            ).fetchall()
        finally:
            c.close()

    def _cos(a, b):
        dot = sum(x * y for x, y in zip(a, b, strict=False))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    tl = [t.lower() for t in terms if len(t) >= 2]
    scored = []
    for r in rows:
        d = dict(r)
        content_l = (d.get("content") or "").lower()
        s = 0.0
        for t in tl:
            if t in content_l:
                s += 2.0
        emb_json = d.get("embedding")
        if query_embedding and emb_json:
            try:
                emb = json.loads(emb_json)
                if isinstance(emb, list) and emb:
                    s += 6.0 * _cos(query_embedding, emb)
            except (ValueError, TypeError):
                pass
        # 时效微加权 (越新越高, 上限 0.01)
        age_days = (time.time() - (d.get("created_at") or 0)) / 86400
        s += max(0.0, 0.01 - age_days * 0.0001)
        d["score"] = round(s, 4)
        scored.append(d)
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:limit]
