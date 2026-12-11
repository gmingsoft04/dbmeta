"""
dbmeta.users — 多用户 / 角色 / 密码 / 重置令牌 (SQLite)

角色:
  admin   全部权限 + 用户管理 + 系统设置
  editor  问库对话 / 体检 / 报告 / 连接与 MCP 配置 (不能管理用户与 LLM Key)
  viewer  只读: 仪表板 / 报告查看 / 审计查看 (不能发起对话与体检)

首次启动: 把环境变量 DBMETA_AUTH_USER/PASSWORD 导入为 admin (线上登录不中断);
之后以用户库为准 (持久化于 /data 卷)。

密码: PBKDF2-HMAC-SHA256 (200k 轮, 随机盐); 重置令牌: 仅存 sha256, 30 分钟一次性。

邀请码: 系统随机生成 (CSPRNG, 20 位 ≈ 98 bit 熵), 不允许人工设定; 默认一次性,
按次数扣减, 可停用; 「校验并消耗邀请码 + 创建用户」在同一事务内完成。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

ROLES = ("admin", "editor", "viewer")
_PBKDF2_ROUNDS = 200_000
_TOKEN_TTL_SECONDS = 30 * 60

_lock = threading.Lock()
_resolver: callable | None = None

# 邀请码字母表: 去掉易混淆的 0/O/1/I/L/U → 30 个符号; 20 位 ≈ 98 bit 熵
_INVITE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_INVITE_LEN = 20
_INVITE_GROUP = 5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'viewer',
  enabled INTEGER NOT NULL DEFAULT 1,
  must_change_pwd INTEGER NOT NULL DEFAULT 0,
  created_at REAL,
  updated_at REAL
);
CREATE TABLE IF NOT EXISTS reset_tokens(
  token_hash TEXT PRIMARY KEY,
  username TEXT NOT NULL,
  expires_at REAL NOT NULL,
  used_at REAL
);
CREATE TABLE IF NOT EXISTS invite_codes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT NOT NULL UNIQUE,
  note TEXT NOT NULL DEFAULT '',
  max_uses INTEGER NOT NULL DEFAULT 1,
  use_count INTEGER NOT NULL DEFAULT 0,
  used_by TEXT NOT NULL DEFAULT '',
  created_by TEXT NOT NULL DEFAULT '',
  created_at REAL,
  revoked INTEGER NOT NULL DEFAULT 0
);
"""


# ===== 路径 =====


def set_resolver(fn) -> None:
    global _resolver
    _resolver = fn


def _db_path() -> Path:
    if _resolver is not None:
        return Path(_resolver())
    return Path(os.environ.get("DBMETA_USERS_DB", "users.db"))


def _conn() -> sqlite3.Connection:
    p = _db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    return c


def init() -> None:
    with _lock:
        _conn().close()


# ===== 密码哈希 =====


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt_hex, dk_hex = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(dk.hex(), dk_hex)
    except (ValueError, TypeError):
        return False


# ===== 用户 CRUD =====


def _row(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    d.pop("password_hash", None)
    return d


def get_user(username: str) -> dict | None:
    with _lock:
        c = _conn()
        try:
            return _row(c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone())
        finally:
            c.close()


def get_user_with_hash(username: str) -> dict | None:
    with _lock:
        c = _conn()
        try:
            r = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            return dict(r) if r else None
        finally:
            c.close()


def list_users() -> list[dict]:
    with _lock:
        c = _conn()
        try:
            return [_row(r) for r in c.execute("SELECT * FROM users ORDER BY id").fetchall()]
        finally:
            c.close()


def count_users() -> int:
    with _lock:
        c = _conn()
        try:
            return int(c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"])
        finally:
            c.close()


def create_user(
    username: str, password: str, role: str = "viewer", must_change_pwd: bool = False
) -> dict:
    if not username or not password:
        raise ValueError("用户名与密码不能为空")
    if role not in ROLES:
        raise ValueError(f"角色必须是 {' / '.join(ROLES)}")
    now = time.time()
    with _lock:
        c = _conn()
        try:
            c.execute(
                "INSERT INTO users(username,password_hash,role,enabled,must_change_pwd,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (
                    username.strip(),
                    hash_password(password),
                    role,
                    1,
                    int(must_change_pwd),
                    now,
                    now,
                ),
            )
            c.commit()
        except sqlite3.IntegrityError as e:
            raise ValueError(f"用户已存在: {username}") from e
        finally:
            c.close()
    return get_user(username) or {}


def update_user(
    username: str,
    role: str | None = None,
    enabled: bool | None = None,
    password: str | None = None,
    must_change_pwd: bool | None = None,
) -> dict:
    if role is not None and role not in ROLES:
        raise ValueError(f"角色必须是 {' / '.join(ROLES)}")
    with _lock:
        c = _conn()
        try:
            sets, args = [], []
            if role is not None:
                sets.append("role=?")
                args.append(role)
            if enabled is not None:
                sets.append("enabled=?")
                args.append(int(enabled))
            if password:
                sets.append("password_hash=?")
                args.append(hash_password(password))
            if must_change_pwd is not None:
                sets.append("must_change_pwd=?")
                args.append(int(must_change_pwd))
            if not sets:
                return get_user(username) or {}
            sets.append("updated_at=?")
            args.append(time.time())
            args.append(username)
            c.execute(f"UPDATE users SET {', '.join(sets)} WHERE username=?", args)
            c.commit()
        finally:
            c.close()
    return get_user(username) or {}


def delete_user(username: str) -> bool:
    with _lock:
        c = _conn()
        try:
            cur = c.execute("DELETE FROM users WHERE username=?", (username,))
            c.execute("DELETE FROM reset_tokens WHERE username=?", (username,))
            c.commit()
            return cur.rowcount > 0
        finally:
            c.close()


def change_password(username: str, old_password: str, new_password: str) -> bool:
    """本人修改密码: 校验旧密码。成功返回 True。"""
    if not new_password or len(new_password) < 6:
        raise ValueError("新密码至少 6 位")
    u = get_user_with_hash(username)
    if not u or not verify_password(old_password, u["password_hash"]):
        return False
    update_user(username, password=new_password, must_change_pwd=False)
    return True


def authenticate(username: str, password: str) -> dict | None:
    """登录校验: 返回用户 dict (不含 hash) 或 None。"""
    u = get_user_with_hash(username)
    if not u or not u.get("enabled"):
        return None
    if not verify_password(password, u["password_hash"]):
        return None
    return _row(u)


# ===== 重置令牌 (忘记密码) =====


def create_reset_token(username: str) -> str | None:
    """生成一次性重置令牌 (明文只返回这一次)。用户不存在返回 None。"""
    if not get_user(username):
        return None
    token = secrets.token_urlsafe(24)
    with _lock:
        c = _conn()
        try:
            c.execute(
                "INSERT INTO reset_tokens(token_hash,username,expires_at) VALUES(?,?,?)",
                (
                    hashlib.sha256(token.encode()).hexdigest(),
                    username,
                    time.time() + _TOKEN_TTL_SECONDS,
                ),
            )
            c.commit()
        finally:
            c.close()
    return token


def reset_password_with_token(token: str, new_password: str) -> bool:
    """用令牌重置密码 (一次性, 30 分钟有效)。"""
    if not new_password or len(new_password) < 6:
        raise ValueError("新密码至少 6 位")
    th = hashlib.sha256(token.encode()).hexdigest()
    with _lock:
        c = _conn()
        try:
            r = c.execute(
                "SELECT * FROM reset_tokens WHERE token_hash=? AND used_at IS NULL", (th,)
            ).fetchone()
            if not r or r["expires_at"] < time.time():
                return False
            c.execute("UPDATE reset_tokens SET used_at=? WHERE token_hash=?", (time.time(), th))
            c.commit()
            username = r["username"]
        finally:
            c.close()
    update_user(username, password=new_password, must_change_pwd=False)
    return True


# ===== 邀请码 (系统随机生成, 不可猜) =====


def generate_invite_code() -> str:
    """随机邀请码, 形如 XXXXX-XXXXX-XXXXX-XXXXX (CSPRNG; 不能人工指定)。"""
    raw = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(_INVITE_LEN))
    return "-".join(raw[i : i + _INVITE_GROUP] for i in range(0, _INVITE_LEN, _INVITE_GROUP))


def normalize_invite_code(code: str) -> str:
    """用户输入归一化: 大写并去掉空格/连字符 (允许少打、多打或小写)。"""
    return re.sub(r"[\s-]", "", code or "").upper()


def _invite_row(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    d["active"] = not d["revoked"] and d["use_count"] < d["max_uses"]
    d["used_by"] = [u for u in (d.get("used_by") or "").split(",") if u]
    return d


def create_invite_codes(
    count: int = 1, max_uses: int = 1, note: str = "", created_by: str = ""
) -> list[dict]:
    """批量生成邀请码, 返回新生成的邀请码 (含完整码值, 供管理员复制分发)。"""
    try:
        count = int(count)
        max_uses = int(max_uses)
    except (TypeError, ValueError) as e:
        raise ValueError("数量与可用次数必须是整数") from e
    if not 1 <= count <= 100:
        raise ValueError("单次生成数量需为 1-100")
    if not 1 <= max_uses <= 1000:
        raise ValueError("每个邀请码的可用次数需为 1-1000")
    note = (note or "").strip()[:100]
    created_by = created_by or ""
    now = time.time()
    out: list[dict] = []
    with _lock:
        c = _conn()
        try:
            for _ in range(count):
                # 碰撞概率可忽略 (98 bit); 保险起见重试
                for _attempt in range(5):
                    code = generate_invite_code()
                    if not c.execute("SELECT 1 FROM invite_codes WHERE code=?", (code,)).fetchone():
                        break
                cur = c.execute(
                    "INSERT INTO invite_codes(code,note,max_uses,use_count,used_by,created_by,"
                    "created_at,revoked) VALUES(?,?,?,?,?,?,?,?)",
                    (code, note, max_uses, 0, "", created_by, now, 0),
                )
                out.append(
                    {
                        "id": cur.lastrowid,
                        "code": code,
                        "note": note,
                        "max_uses": max_uses,
                        "use_count": 0,
                        "used_by": [],
                        "created_by": created_by,
                        "created_at": now,
                        "revoked": 0,
                        "active": True,
                    }
                )
            c.commit()
        finally:
            c.close()
    return out


def list_invite_codes(limit: int = 500) -> list[dict]:
    with _lock:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT * FROM invite_codes ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [_invite_row(r) for r in rows]
        finally:
            c.close()


def count_active_invite_codes() -> int:
    """有效 (未停用且未用完) 的邀请码数量。"""
    with _lock:
        c = _conn()
        try:
            r = c.execute(
                "SELECT COUNT(*) AS n FROM invite_codes WHERE revoked=0 AND use_count < max_uses"
            ).fetchone()
            return int(r["n"])
        finally:
            c.close()


def update_invite_code(code: str, note: str | None = None) -> dict | None:
    """修改邀请码备注 (分配给谁 / 哪个部门)。邀请码本身不可改。"""
    note = (note or "").strip()[:100]
    with _lock:
        c = _conn()
        try:
            if not c.execute("SELECT 1 FROM invite_codes WHERE code=?", (code,)).fetchone():
                return None
            c.execute("UPDATE invite_codes SET note=? WHERE code=?", (note, code))
            c.commit()
        finally:
            c.close()
    return _invite_row(_select_invite(code))


def _select_invite(code: str):
    with _lock:
        c = _conn()
        try:
            return c.execute("SELECT * FROM invite_codes WHERE code=?", (code,)).fetchone()
        finally:
            c.close()


def revoke_invite_code(code: str) -> dict | None:
    """停用邀请码 (立即失效, 不可恢复; 保留记录以备追溯)。"""
    with _lock:
        c = _conn()
        try:
            cur = c.execute("UPDATE invite_codes SET revoked=1 WHERE code=?", (code,))
            c.commit()
            if cur.rowcount != 1:
                return None
        finally:
            c.close()
    return _invite_row(_select_invite(code))


def register_with_invite_code(
    code: str, username: str, password: str, role: str = "viewer"
) -> tuple[dict, int | None]:
    """邀请注册: 校验并消耗邀请码 + 创建用户, 在同一事务内完成。返回 (用户, 邀请码 id)。

    邀请码错误 / 已用完 / 已停用 → PermissionError; 用户已存在 → ValueError。
    任何一步失败都会回滚 (不会白扣邀请码次数); 进程内加锁 + 条件 UPDATE 保证不被超用。
    """
    if role not in ROLES:
        raise ValueError(f"角色必须是 {' / '.join(ROLES)}")
    if not username or not password:
        raise ValueError("用户名与密码不能为空")
    norm = normalize_invite_code(code)
    pw_hash = hash_password(password)  # 慢操作 (PBKDF2) 放在锁外
    now = time.time()
    with _lock:
        c = _conn()
        try:
            matched = None
            if norm:
                rows = c.execute(
                    "SELECT code FROM invite_codes WHERE revoked=0 AND use_count < max_uses"
                ).fetchall()
                for r in rows:
                    # 常量时间比较, 不泄露时序信息
                    if hmac.compare_digest(normalize_invite_code(r["code"]), norm):
                        matched = r["code"]
                        break
            if matched is None:
                raise PermissionError("邀请码无效")
            cur = c.execute(
                "UPDATE invite_codes SET use_count=use_count+1,"
                "used_by=CASE WHEN used_by='' THEN ? ELSE used_by||','||? END "
                "WHERE code=? AND revoked=0 AND use_count < max_uses",
                (username, username, matched),
            )
            if cur.rowcount != 1:
                raise PermissionError("邀请码无效")
            c.execute(
                "INSERT INTO users(username,password_hash,role,enabled,must_change_pwd,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (username.strip(), pw_hash, role, 1, 0, now, now),
            )
            invite_id = c.execute(
                "SELECT id FROM invite_codes WHERE code=?", (matched,)
            ).fetchone()["id"]
            c.commit()
        except sqlite3.IntegrityError as e:
            raise ValueError(f"用户已存在: {username}") from e
        finally:
            c.close()
    return get_user(username) or {}, invite_id


def bootstrap_from_env(env_user: str, env_password: str) -> str | None:
    """用户库为空时, 把环境变量账号导入为 admin。返回导入的用户名 (无操作返回 None)。"""
    if count_users() > 0:
        return None
    if not env_user or not env_password:
        return None
    create_user(env_user, env_password, role="admin")
    return env_user
