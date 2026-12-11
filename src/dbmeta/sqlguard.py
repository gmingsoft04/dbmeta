"""
dbmeta.sqlguard — 只读 SQL 守卫（问库对话的安全边界）

只放行单条只读语句：SELECT / SHOW / EXPLAIN / DESC(RIBE) / WITH(→SELECT)。
配套动作：
  - 多语句拒绝（仅容忍末尾单个分号）
  - 拒绝 INTO OUTFILE/DUMPFILE、FOR UPDATE/SHARE（锁写）、睡眠函数
  - WITH 语句内出现 INSERT/UPDATE/DELETE 直接拒绝（PG 可写 CTE）
  - SELECT/WITH 无 LIMIT 时自动补 LIMIT 200（防全表搬运刷爆内存/上下文）
    已知限制: 不做顶层语法分析, 语句内任何位置出现 LIMIT 即视为已有保护。
"""

from __future__ import annotations

import re

_MAX_LIMIT = 200

_ALLOWED_HEAD = re.compile(r"^\s*(SELECT|SHOW|EXPLAIN|DESCRIBE|DESC|WITH)\b", re.IGNORECASE)
_FORBIDDEN_HEAD = re.compile(
    r"^\s*(INSERT|UPDATE|DELETE|MERGE|REPLACE|CREATE|ALTER|DROP|TRUNCATE|"
    r"GRANT|REVOKE|CALL|DO|SET|USE|LOCK|UNLOCK|LOAD|HANDLER|RENAME|PREPARE|"
    r"EXECUTE|VACUUM|COPY|COMMENT|REINDEX|CLUSTER|LISTEN|NOTIFY|ANALYZE)\b",
    re.IGNORECASE,
)
_FORBIDDEN_ANY = re.compile(
    r"\b(INTO\s+(OUTFILE|DUMPFILE)|FOR\s+UPDATE|FOR\s+SHARE|"
    r"LOCK\s+IN\s+SHARE\s+MODE|pg_sleep\s*\(|sleep\s*\(|benchmark\s*\()",
    re.IGNORECASE,
)
_WRITE_IN_WITH = re.compile(r"\b(INSERT|UPDATE|DELETE|MERGE)\b", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\blimit\b", re.IGNORECASE)


class SQLRejected(ValueError):
    """非只读/不安全的 SQL，拒绝执行。"""


def strip_comments(sql: str) -> str:
    """去掉 -- 行注释与 块注释（避免用注释伪装成只读语句）。"""
    s = re.sub(r"--[^\n]*", " ", sql)
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S)
    return s


def check(sql: str, max_limit: int = _MAX_LIMIT) -> str:
    """校验并返回可执行 SQL（SELECT/WITH 自动补 LIMIT）。不合法抛 SQLRejected。"""
    if not sql or not sql.strip():
        raise SQLRejected("SQL 为空")
    s = strip_comments(sql).strip()
    if s.endswith(";"):
        s = s[:-1].strip()
    if not s:
        raise SQLRejected("SQL 为空")
    if ";" in s:
        raise SQLRejected("只允许单条语句")
    if _FORBIDDEN_HEAD.match(s) or not _ALLOWED_HEAD.match(s):
        raise SQLRejected("只允许只读查询 (SELECT / SHOW / EXPLAIN / DESC / WITH)")
    if _FORBIDDEN_ANY.search(s):
        raise SQLRejected("包含被禁止的子句 (INTO OUTFILE / FOR UPDATE / 睡眠函数等)")
    if s[:5].upper() == "WITH " and _WRITE_IN_WITH.search(s):
        raise SQLRejected("CTE 中不允许出现写操作 (INSERT/UPDATE/DELETE)")
    if re.match(r"^\s*(SELECT|WITH)\b", s, re.IGNORECASE) and not _LIMIT_RE.search(s):
        s = f"{s}\nLIMIT {max_limit}"
    return s
