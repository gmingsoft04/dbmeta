"""
dbmeta.audit — 审计日志 (谁 在 什么时候 对 什么 做了什么)

落 SQLite (与运行时配置同目录: 容器 /data/audit.db, 随配置卷持久化)。
记录内容: 时间 / 用户 / 来源 IP / 动作 / 资源 / 详情(JSON, 已脱敏) / request_id。

设计要点:
  - 写审计绝不抛异常 (审计失败不能影响主流程), 失败只记一条 warning 日志;
  - 详情字段自动脱敏 (复用 logging_setup.redact), 密码/Key 不会落库;
  - 提供查询 (分页 + 动作/用户过滤) 与 CSV 导出, 供合规审计与排障。
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
import time
from pathlib import Path

from dbmeta.logging_setup import get_logger, redact

_lock = threading.Lock()
_path_resolver = None
_log = get_logger("dbmeta.audit")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  user TEXT,
  ip TEXT,
  action TEXT NOT NULL,
  resource TEXT,
  status TEXT,
  detail TEXT,
  request_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user);
"""


def set_resolver(fn) -> None:
    """注入 db 路径解析函数 (web: RUNTIME_ENV.parent / audit.db)。"""
    global _path_resolver
    _path_resolver = fn


def _db_path() -> Path:
    if _path_resolver is not None:
        return Path(_path_resolver())
    import os

    return Path(os.environ.get("DBMETA_AUDIT_DB", "audit.db"))


def _conn() -> sqlite3.Connection:
    p = _db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    return c


def init() -> None:
    """建表 (幂等)。"""
    try:
        with _lock:
            _conn().close()
    except Exception as e:  # pragma: no cover
        _log.warning("audit init failed: %s", e)


def record(
    action: str,
    user: str | None = None,
    ip: str | None = None,
    resource: str | None = None,
    status: str = "ok",
    detail: dict | None = None,
    request_id: str | None = None,
) -> None:
    """写一条审计记录 (失败不影响主流程)。"""
    try:
        payload = json.dumps(redact(detail or {}), ensure_ascii=False, default=str)
        with _lock:
            c = _conn()
            try:
                c.execute(
                    "INSERT INTO audit_log(ts,user,ip,action,resource,status,detail,request_id)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (
                        time.time(),
                        user,
                        ip,
                        action,
                        resource,
                        status,
                        payload,
                        request_id,
                    ),
                )
                c.commit()
            finally:
                c.close()
    except Exception as e:  # pragma: no cover
        _log.warning("audit write failed: %s", e)


def query(
    action: str | None = None,
    user: str | None = None,
    since: float | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    """查询审计记录 (倒序)。"""
    sql = "SELECT * FROM audit_log WHERE 1=1"
    args: list = []
    if action:
        sql += " AND action LIKE ?"
        args.append(f"%{action}%")
    if user:
        sql += " AND user = ?"
        args.append(user)
    if since:
        sql += " AND ts >= ?"
        args.append(since)
    sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
    args.extend([max(1, min(int(limit), 1000)), max(0, int(offset))])
    with _lock:
        c = _conn()
        try:
            rows = c.execute(sql, args).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["detail"] = json.loads(d.get("detail") or "{}")
                except ValueError:
                    pass
                d["time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d["ts"]))
                out.append(d)
            return out
        finally:
            c.close()


def count(action: str | None = None, user: str | None = None) -> int:
    sql = "SELECT COUNT(*) AS n FROM audit_log WHERE 1=1"
    args: list = []
    if action:
        sql += " AND action LIKE ?"
        args.append(f"%{action}%")
    if user:
        sql += " AND user = ?"
        args.append(user)
    with _lock:
        c = _conn()
        try:
            return int(c.execute(sql, args).fetchone()["n"])
        finally:
            c.close()


def export_csv(action: str | None = None, user: str | None = None, limit: int = 5000) -> str:
    """导出 CSV 文本 (含表头)。"""
    rows = query(action=action, user=user, limit=limit)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["time", "user", "ip", "action", "resource", "status", "detail", "request_id"])
    for r in rows:
        detail = r.get("detail")
        writer.writerow(
            [
                r.get("time"),
                r.get("user"),
                r.get("ip"),
                r.get("action"),
                r.get("resource"),
                r.get("status"),
                json.dumps(detail, ensure_ascii=False) if isinstance(detail, dict) else detail,
                r.get("request_id"),
            ]
        )
    return buf.getvalue()


def purge(older_than_days: float = 90) -> int:
    """清理旧记录 (保留期)。返回删除条数。"""
    cutoff = time.time() - older_than_days * 86400
    with _lock:
        c = _conn()
        try:
            cur = c.execute("DELETE FROM audit_log WHERE ts < ?", (cutoff,))
            c.commit()
            return cur.rowcount
        finally:
            c.close()
