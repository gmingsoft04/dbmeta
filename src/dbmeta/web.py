"""
dbmeta.web — Flask 入口 (Vue 3 前端 + 4 个 API)

启动:
  dbmeta-web                       # 默认 127.0.0.1:5008
  dbmeta-web --host 0.0.0.0 --port 8080

认证:
  除 /api/health 外, 所有 /api/* 都需要登录 (session cookie).
  环境变量: DBMETA_AUTH_USER (默认 admin)
           DBMETA_AUTH_PASSWORD (默认 dbmeta)
           DBMETA_AUTH_ENABLED (默认 1, 设 0 可关闭认证)
           DBMETA_SECRET_KEY (session 签名密钥, 生产必须设置)
           DBMETA_SESSION_DAYS (session 有效期, 默认 7 天)

路由:
  /                                  → Vue SPA 入口 (index.html)
  /webui/<path>                      → 静态资源 (vite build 产物)
  /webui/assets/<file>                → JS / CSS / 字体
  /api/health                        → 健康检查 (免登录)
  /api/login  (POST)                 → 登录
  /api/logout (POST)                 → 退出登录
  /api/me                            → 当前登录状态
  /api/doctor                        → DB + LLM + experts 自检
  /api/databases                     → 业务库列表 (支持 ?db_type=mysql|postgres)
  /api/databases/<db>/tables         → 单库表清单
  /api/report  (POST)                → 触发体检
  /api/reports                       → 报告历史列表
  /api/reports/<name>                → 单个报告 (parsed JSON)
  /api/settings  (GET/POST)          → 读 / 写运行时配置 (.env 风格)

注: 配置写入到一个 /app/.env.runtime 文件, 容器重启需重新加载.
    (TODO: 未来集成 docker restart 触发 reload)
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Flask,
    Response,
    abort,
    g,
    jsonify,
    request,
    send_from_directory,
    session,
)
from flask_cors import CORS
from openai import OpenAI

from dbmeta import __version__
from dbmeta import audit as _audit
from dbmeta import chat as _chat
from dbmeta import chatstore as _chatstore
from dbmeta import memory as _memory
from dbmeta import sqlguard as _sqlguard
from dbmeta import users as _users
from dbmeta._utf8 import use_utf8_stdio
from dbmeta.adapters import get_adapter
from dbmeta.logging_setup import new_request_id, request_context, setup_logging
from dbmeta.orchestrator import get_provider as _get_provider
from dbmeta.pipeline import health_check, write_report
from dbmeta.tools import check_ident
from dbmeta.tools import list_databases as _list_databases
from dbmeta.tools import list_tables as _list_tables

# Vue build 产物路径 (容器内可用 DBMETA_WEBUI_DIST 覆盖)
WEBUI_DIST = Path(
    os.environ.get("DBMETA_WEBUI_DIST", str(Path(__file__).parent / "webui" / "dist"))
)

# 报告目录 (环境变量覆盖)
REPORTS_DIR = Path(os.environ.get("DBMETA_REPORTS_DIR", "./reports")).resolve()
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# 项目根目录 (src/dbmeta/web.py → src → <root>)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 容器内运行时配置路径 (镜像 WORKDIR=/app)
_CONTAINER_RUNTIME_ENV = Path("/app/.env.runtime")


def _default_runtime_env() -> Path:
    """解析「运行时配置」路径 (Web UI 可写)。

    优先显式环境变量 DBMETA_RUNTIME_ENV; 其次容器内 /app/.env.runtime
    (镜像 WORKDIR=/app); 其余情况 (本地开发) 退回项目根 .env.runtime。
    否则 Windows 会把 "/app/.env.runtime" 解析成 "C:\\app\\.env.runtime",
    设置页改完静默不生效。
    """
    explicit = os.environ.get("DBMETA_RUNTIME_ENV")
    if explicit:
        return Path(explicit)
    if os.name != "nt" and _CONTAINER_RUNTIME_ENV.parent.is_dir():
        return _CONTAINER_RUNTIME_ENV
    return PROJECT_ROOT / ".env.runtime"


# 运行时配置 (Web UI 可写)
RUNTIME_ENV = _default_runtime_env()

# 问库对话持久化 (SQLite): 与运行时配置同目录 → 容器里在 /data 配置卷, 重建不丢
_chatstore.set_resolver(lambda: RUNTIME_ENV.parent / "chat.db")


def load_runtime_env_into_environ() -> list[str]:
    """把 RUNTIME_ENV 里的键值回灌进 os.environ（不覆盖已显式传入的变量）。

    orchestrator.get_provider() / adapters 只读 os.environ（大写键），而 Web 设置页
    存的是小写键（deepseek_api_key / mysql_host ...），所以这里统一转大写，
    否则「设置页保存成功但体检仍报没有 LLM provider」。
    返回本次真正写入的键名（值不打印，避免泄漏 API key）。
    """
    applied = []
    for k, v in _load_runtime_env().items():
        key = (k or "").strip().upper()
        if not key or not str(v).strip():
            continue
        if key not in os.environ:
            os.environ[key] = str(v).strip()
            applied.append(key)
    return applied


# ===== 连接管理 (多 MySQL / 多 PostgreSQL) =====
# 连接配置存 JSON 文件 (与运行时配置同目录: 容器 /data/connections.json,
# 本地 项目根/connections.json)。适配器通过 get_adapter(config=...) 接收
# 显式连接参数, 不再依赖全局环境变量 → 可同时配置多个实例。
_ALLOWED_DB_TYPES = ("mysql", "postgres")


def _connections_file() -> Path:
    return RUNTIME_ENV.parent / "connections.json"


def _mcp_config_file() -> Path:
    """外部 MCP server 配置 (与连接配置同目录 → 容器 /data, 重建不丢)。"""
    return RUNTIME_ENV.parent / "mcp.json"


def _load_mcp_servers() -> list[dict]:
    """读取已配置的外部 MCP server 列表。"""
    fp = _mcp_config_file()
    if not fp.exists():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("servers", []) if isinstance(data, dict) else data
    return [s for s in items if isinstance(s, dict) and s.get("name")]


def _save_mcp_servers(servers: list[dict]) -> None:
    fp = _mcp_config_file()
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(json.dumps({"servers": servers}, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_connections() -> list[dict]:
    fp = _connections_file()
    if not fp.exists():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, list):  # 容错: 早期手写格式
        items = data
    elif isinstance(data, dict):
        items = data.get("connections", [])
    else:
        items = []
    return [c for c in items if isinstance(c, dict) and c.get("id")]


def _save_connections(conns: list[dict]) -> None:
    fp = _connections_file()
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(
        json.dumps({"connections": conns}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _validate_connection(data: dict) -> dict:
    """校验并归一化一条连接配置; 不合法抛 ValueError (→ 400)。"""
    name = str(data.get("name") or "").strip()
    db_type = str(data.get("db_type") or "").strip().lower()
    host = str(data.get("host") or "").strip()
    if not name:
        raise ValueError("连接名称不能为空")
    if db_type not in _ALLOWED_DB_TYPES:
        raise ValueError(f"db_type 必须是 {' / '.join(_ALLOWED_DB_TYPES)}")
    if not host:
        raise ValueError("主机不能为空")
    default_port = 3306 if db_type == "mysql" else 5432
    try:
        port = int(data.get("port") or default_port)
    except (TypeError, ValueError) as e:
        raise ValueError(f"端口必须是整数: {data.get('port')!r}") from e
    if not 1 <= port <= 65535:
        raise ValueError(f"端口超出范围 (1-65535): {port}")
    return {
        "id": str(data.get("id") or "").strip() or secrets.token_hex(4),
        "name": name,
        "db_type": db_type,
        "host": host,
        "port": port,
        "user": str(data.get("user") or "").strip(),
        "password": str(data.get("password") or ""),
        "database": str(data.get("database") or "").strip(),
    }


def _resolve_adapter(conn_id: str | None = None, db_type: str | None = None):
    """按连接 ID 取适配器; 没有 conn 参数时回退旧行为 (db_type/环境变量)。

    返回 (adapter, 连接配置|None); conn 指定但不存在抛 ValueError。
    """
    if conn_id:
        for c in _load_connections():
            if c.get("id") == conn_id:
                return get_adapter(config=c), c
        raise ValueError(f"连接不存在: {conn_id}")
    return get_adapter(db_type), None


# 报告头里的连接标记 (write_report 写入), 报告列表据此显示来源实例
_CONN_LINE_RE = re.compile(r"\*\*连接\*\*: (.+)")


def _report_connection(fp: Path) -> str:
    try:
        with open(fp, encoding="utf-8") as f:
            head = f.read(800)
    except OSError:
        return ""
    m = _CONN_LINE_RE.search(head)
    return m.group(1).strip() if m else ""


# ===== 认证默认值 (可被环境变量覆盖, 见 create_app) =====
DEFAULT_AUTH_USER = "admin"
DEFAULT_AUTH_PASSWORD = "dbmeta"
DEFAULT_SECRET_KEY = "dbmeta-dev-secret-change-me"

# 关闭认证时 /api/me 返回的占位用户名
ANON_USER = "anonymous"

# 免登录的 API 路径 (健康检查供 Jenkins/探针使用)
PUBLIC_API_PATHS = {
    "/api/health",
    "/api/login",
    "/api/logout",
    "/api/me",
    "/api/reset-password",
    "/api/register",
    "/api/registration",
}

# 上下文压缩阈值: 未摘要覆盖的近期消息达到该数量时触发滚动摘要 (保留最近 6 条)
_COMPACTION_THRESHOLD = 10
_COMPACTION_KEEP = 6


def _bool(s: str | None, default: bool = False) -> bool:
    if s is None:
        return default
    return s.lower() in ("1", "true", "yes", "on")


def _tcp_reachable(host: str, port: int, timeout: float = 2.0) -> tuple[bool, str]:
    """轻量 TCP 连通性探测 (doctor 用), 返回 (ok, error)。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, ""
    except OSError as e:
        return False, str(e)


def _llm_endpoint(url: str) -> tuple[str, int]:
    """从 base_url 提取 (host, port) 供连通性探测。"""
    p = urlsplit(url)
    port = p.port or (443 if p.scheme == "https" else 80)
    return p.hostname or "", port


def _db_error(e: Exception, action: str) -> tuple[dict, int]:
    """把底层 DB 异常翻译成结构化 JSON, 供前端直接展示。

    ValueError 视为调用方参数错误 (400), 其余 (驱动连接/认证/超时) 视为
    数据库不可用 (503), 并给出环境变量提示 —— 不再裸 500 HTML。
    """
    msg = str(e).strip() or e.__class__.__name__
    if isinstance(e, ValueError):
        return {"error": msg, "code": "BAD_REQUEST"}, 400
    return (
        {
            "error": f"{action}失败: {msg}。请检查数据库连通性及 MYSQL_HOST/PG_HOST 等环境变量。",
            "code": "DB_UNAVAILABLE",
            "hint": (
                "配置 MYSQL_HOST/MYSQL_PORT/MYSQL_USER/MYSQL_PASSWORD "
                "(或 PG_HOST/PG_PORT/PG_USER/PG_PASSWORD) 后重启容器"
            ),
        },
        503,
    )


def create_app() -> Flask:
    app = Flask(
        __name__,
        static_folder=None,  # 我们自己处理 /webui/*
    )
    app.config["JSON_AS_ASCII"] = False
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
    CORS(app, resources={r"/api/*": {"origins": "*"}})

    # ===== 日志 (结构化 JSON lines) + 审计 =====
    _log = setup_logging()
    _audit.set_resolver(lambda: RUNTIME_ENV.parent / "audit.db")
    _audit.init()
    app.logger.handlers = list(logging.getLogger().handlers)
    app.logger.setLevel(logging.getLogger().level)
    app.logger.propagate = False

    # 设置页(容器里持久化)的配置回灌 os.environ, 否则 LLM provider 永远选不到
    applied = load_runtime_env_into_environ()
    if applied:
        _log.info(
            "runtime config loaded",
            extra={"action": "config.load", "resource": str(RUNTIME_ENV)},
        )
    _chatstore.init()  # 问库会话建表/迁移 (幂等)

    # ===== 认证配置 (环境变量覆盖) =====
    auth_user = os.environ.get("DBMETA_AUTH_USER") or DEFAULT_AUTH_USER
    auth_password = os.environ.get("DBMETA_AUTH_PASSWORD") or DEFAULT_AUTH_PASSWORD
    auth_enabled = _bool(os.environ.get("DBMETA_AUTH_ENABLED"), True)
    secret_key = os.environ.get("DBMETA_SECRET_KEY") or DEFAULT_SECRET_KEY
    session_days = int(os.environ.get("DBMETA_SESSION_DAYS", "7"))

    # 多用户库: 首次启动把 env 账号导入为 admin (线上登录不中断)
    _users.set_resolver(lambda: RUNTIME_ENV.parent / "users.db")
    _users.init()
    if auth_enabled:
        bootstrapped = _users.bootstrap_from_env(auth_user, auth_password)
        if bootstrapped:
            _log.info("bootstrap admin user from env", extra={"action": "user.bootstrap"})

    app.secret_key = secret_key
    app.config.update(
        SESSION_COOKIE_NAME="dbmeta_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=session_days),
    )

    def _current_user() -> str | None:
        if not auth_enabled:
            return ANON_USER
        user = session.get("user")
        if isinstance(user, str) and user:
            u = _users.get_user(user)
            if u and u.get("enabled"):
                return user
        return None

    def _current_role() -> str:
        """当前用户角色; 认证关闭时视为 admin。"""
        if not auth_enabled:
            return "admin"
        user = _current_user()
        if not user or user == ANON_USER:
            return "viewer"
        u = _users.get_user(user)
        return (u or {}).get("role") or "viewer"

    # 角色 → 允许的 API 前缀 (越具体的越优先; 未列出的 GET 默认 viewer 可读)
    _ROLE_RULES: list[tuple[str, str, set[str]]] = [
        # (method-set, path-prefix, roles)
        ({"GET", "POST", "DELETE", "PUT"}, "/api/users", {"admin"}),
        # 运行时配置含 LLM API Key、MCP 配置 env 含第三方 token: 读和写都只给 admin
        ({"GET", "POST", "DELETE", "PUT"}, "/api/settings", {"admin"}),
        ({"GET", "POST", "DELETE", "PUT"}, "/api/mcp", {"admin"}),
        ({"GET", "POST", "DELETE", "PUT"}, "/api/invite-codes", {"admin"}),
        ({"POST", "DELETE", "PUT"}, "/api/connections", {"admin", "editor"}),
        ({"POST"}, "/api/report", {"admin", "editor"}),
        ({"POST"}, "/api/chat", {"admin", "editor"}),
        ({"POST"}, "/api/chat/cancel", {"admin", "editor"}),
        ({"DELETE"}, "/api/chat/sessions", {"admin", "editor"}),
        ({"DELETE", "POST"}, "/api/memories", {"admin"}),
    ]

    def _role_allowed(method: str, path: str) -> bool:
        role = _current_role()
        if role == "admin":
            return True
        # 所有登录用户都能改自己的密码 (path 在白名单外但属于自助操作)
        if path == "/api/me/password" and method == "POST":
            return True
        for methods, prefix, roles in _ROLE_RULES:
            if method in methods and (path == prefix or path.startswith(prefix + "/")):
                return role in roles
        if method == "GET":
            return True  # 只读接口所有角色可读
        return False

    def _client_ip() -> str:
        """真实客户端 IP (前置反代场景)。

        只信任最后一跳: X-Real-IP 由我方 nginx 用 $remote_addr 覆盖写入, 客户端无法伪造;
        否则取 X-Forwarded-For 最后一段 (即 $proxy_add_x_forwarded_for 追加的真实对端),
        首段可能是客户端自带的伪造值, 不能用。都没有则回退 TCP 对端地址。
        """
        real = (request.headers.get("X-Real-IP") or "").strip()
        if real:
            return real
        xff = request.headers.get("X-Forwarded-For") or ""
        if xff.strip():
            return xff.split(",")[-1].strip()
        return request.remote_addr or ""

    # ===== 请求上下文: request-id + 用户/IP + 访问日志 + 审计 =====
    @app.before_request
    def _request_context():
        rid = request.headers.get("X-Request-ID") or new_request_id()
        g.request_id = rid
        g.started_at = time.time()
        user = None
        try:
            user = _current_user()
        except Exception:
            user = None
        if not user or user == ANON_USER:
            # 认证关闭时仍记录会话里的用户名 (可追溯), 而不是统一 anonymous
            try:
                user = session.get("user") or user or ANON_USER
            except Exception:
                user = user or ANON_USER
        g.audit_user = user
        g.audit_ip = _client_ip()
        request_context_ctx = request_context(request_id=rid, user=g.audit_user, ip=g.audit_ip)
        request_context_ctx.__enter__()
        g._ctx_mgr = request_context_ctx

    @app.after_request
    def _finish_request(response):
        rid = getattr(g, "request_id", None)
        if rid:
            response.headers["X-Request-ID"] = rid
        path = request.path
        if path.startswith("/api/") and path not in PUBLIC_API_PATHS:
            dur = int((time.time() - getattr(g, "started_at", time.time())) * 1000)
            _log.info(
                f"{request.method} {path} -> {response.status_code}",
                extra={
                    "action": "http.request",
                    "resource": path,
                    "status": response.status_code,
                    "duration_ms": dur,
                },
            )
        mgr = getattr(g, "_ctx_mgr", None)
        if mgr is not None:
            try:
                mgr.__exit__(None, None, None)
            except Exception:
                pass
        return response

    def _audit_event(
        action: str,
        resource: str | None = None,
        status: str = "ok",
        detail: dict | None = None,
    ) -> None:
        """记录一条审计 (用户/IP/request_id 自动带上)。"""
        _audit.record(
            action,
            user=getattr(g, "audit_user", None),
            ip=getattr(g, "audit_ip", None),
            resource=resource,
            status=status,
            detail=detail,
            request_id=getattr(g, "request_id", None),
        )

    # ===== 认证守卫: 拦截所有 /api/* (除白名单) + 角色权限 =====
    @app.before_request
    def _guard_api():
        path = request.path
        if not path.startswith("/api/"):
            return None
        if request.method == "OPTIONS":  # CORS 预检放行
            return None
        if path in PUBLIC_API_PATHS or path.rstrip("/") in PUBLIC_API_PATHS:
            return None
        if _current_user() is None:
            return jsonify({"error": "未登录或登录已过期", "code": "UNAUTHORIZED"}), 401
        if not _role_allowed(request.method, path):
            _audit_event(
                "auth.denied",
                resource=path,
                status="forbidden",
                detail={"method": request.method, "role": _current_role()},
            )
            return jsonify({"error": "权限不足", "code": "FORBIDDEN"}), 403
        return None

    # ===== API: 登录 (多用户库) =====
    @app.route("/api/login", methods=["POST"])
    def api_login():
        data = request.get_json(silent=True) or request.form or {}
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        if not auth_enabled:
            session.permanent = True
            session["user"] = username or auth_user
            return jsonify(
                {"ok": True, "username": session["user"], "auth_enabled": False, "role": "admin"}
            )
        u = _users.authenticate(username, password) if username and password else None
        if not u:
            time.sleep(0.3)  # 轻微延时, 降低暴力破解速率
            ip = getattr(g, "audit_ip", "")
            app.logger.warning("login failed: user=%r ip=%s", username, ip)
            _audit_event(
                "auth.login",
                resource=username,
                status="denied",
                detail={"ip": ip},
            )
            return jsonify({"error": "用户名或密码错误"}), 401
        session.permanent = True
        session["user"] = u["username"]
        g.audit_user = u["username"]  # 请求进入时尚无会话; 审计要记真实登录人
        app.logger.info("login ok: user=%r ip=%s", u["username"], getattr(g, "audit_ip", ""))
        _audit_event(
            "auth.login",
            resource=u["username"],
            detail={"ip": request.remote_addr, "role": u["role"]},
        )
        return jsonify(
            {
                "ok": True,
                "username": u["username"],
                "auth_enabled": True,
                "role": u["role"],
                "must_change_pwd": bool(u.get("must_change_pwd")),
            }
        )

    # ===== API: 退出登录 =====
    @app.route("/api/logout", methods=["POST"])
    def api_logout():
        session.clear()
        return jsonify({"ok": True})

    # ===== API: 当前登录状态 =====
    @app.route("/api/me")
    def api_me():
        user = _current_user()
        return jsonify(
            {
                "authenticated": user is not None,
                "username": user or session.get("user") or "",
                "auth_enabled": auth_enabled,
                "role": _current_role() if user else "",
            }
        )

    # ===== API: 本人修改密码 =====
    @app.route("/api/me/password", methods=["POST"])
    def api_change_my_password():
        data = request.json or {}
        old = data.get("old_password") or ""
        new = data.get("new_password") or ""
        user = _current_user()
        if not user or user == ANON_USER:
            return jsonify({"error": "认证已关闭, 无需修改"}), 400
        try:
            ok = _users.change_password(user, old, new)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        _audit_event("password.change", resource=user, status="ok" if ok else "denied")
        if not ok:
            return jsonify({"error": "旧密码不正确"}), 400
        return jsonify({"ok": True})

    # ===== API: 忘记密码 (用重置令牌) =====
    @app.route("/api/reset-password", methods=["POST"])
    def api_reset_password():
        data = request.json or {}
        token = (data.get("token") or "").strip()
        new = data.get("new_password") or ""
        if not token or not new:
            return jsonify({"error": "需要 token 与新密码"}), 400
        try:
            ok = _users.reset_password_with_token(token, new)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        _audit_event("password.reset", status="ok" if ok else "denied")
        if not ok:
            return jsonify({"error": "令牌无效或已过期"}), 400
        return jsonify({"ok": True})

    # ===== API: 注册开关 (公开, 登录页/邀请页读取) =====
    def _registration_cfg() -> dict:
        """注册配置来自运行时配置 (.env.runtime)。

        registration_enabled: 是否开放自助注册 (默认关)
        registration_mode:     invite (默认, 必须凭有效邀请码) / open (任何人可直接注册)
        default_role:          注册用户的默认角色 (默认 viewer)
        """
        cfg = _load_runtime_env()
        raw = str(cfg.get("registration_enabled") or "").strip().lower()
        role = (cfg.get("default_role") or "viewer").strip()
        mode = str(cfg.get("registration_mode") or "invite").strip().lower()
        return {
            "enabled": raw in ("1", "true", "yes", "on"),
            "mode": mode if mode in ("invite", "open") else "invite",
            "default_role": role if role in _users.ROLES else "viewer",
        }

    @app.route("/api/registration")
    def api_registration_info():
        cfg = _registration_cfg()
        invite_required = cfg["mode"] == "invite"
        return jsonify(
            {
                "enabled": cfg["enabled"] and auth_enabled,
                "mode": cfg["mode"],
                "invite_required": invite_required,
                "default_role": cfg["default_role"],
            }
        )

    # ===== API: 用户管理 (admin) =====
    @app.route("/api/users")
    def api_users_list():
        return jsonify({"users": _users.list_users(), "roles": list(_users.ROLES)})

    @app.route("/api/users", methods=["POST"])
    def api_users_create():
        data = request.json or {}
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        role = (data.get("role") or "viewer").strip()
        try:
            u = _users.create_user(
                username, password, role, must_change_pwd=bool(data.get("must_change_pwd"))
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        _audit_event("user.create", resource=username, detail={"role": role})
        return jsonify({"ok": True, "user": u})

    @app.route("/api/users/<username>", methods=["PUT"])
    def api_users_update(username):
        data = request.json or {}
        me = _current_user()
        if username == me and data.get("role") and data.get("role") != "admin":
            return jsonify({"error": "不能降低自己的管理员角色"}), 400
        if username == me and data.get("enabled") is False:
            return jsonify({"error": "不能禁用自己"}), 400
        try:
            u = _users.update_user(
                username,
                role=(data.get("role") or None),
                enabled=(bool(data["enabled"]) if "enabled" in data else None),
                password=(data.get("password") or None),
                must_change_pwd=(
                    bool(data["must_change_pwd"]) if "must_change_pwd" in data else None
                ),
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if not u:
            return jsonify({"error": "用户不存在"}), 404
        _audit_event(
            "user.update",
            resource=username,
            detail={"role": u.get("role"), "enabled": u.get("enabled")},
        )
        return jsonify({"ok": True, "user": u})

    @app.route("/api/users/<username>", methods=["DELETE"])
    def api_users_delete(username):
        if username == _current_user():
            return jsonify({"error": "不能删除自己"}), 400
        admins = [u for u in _users.list_users() if u["role"] == "admin" and u["enabled"]]
        target = _users.get_user(username)
        if target and target["role"] == "admin" and len(admins) <= 1:
            return jsonify({"error": "至少保留一个启用的管理员"}), 400
        if not _users.delete_user(username):
            return jsonify({"error": "用户不存在"}), 404
        _audit_event("user.delete", resource=username)
        return jsonify({"ok": True})

    @app.route("/api/users/<username>/reset-token", methods=["POST"])
    def api_users_reset_token(username):
        """admin 为他人生成一次性重置令牌 (30 分钟有效)。"""
        token = _users.create_reset_token(username)
        if not token:
            return jsonify({"error": "用户不存在"}), 404
        _audit_event("password.reset_token", resource=username)
        return jsonify({"ok": True, "token": token, "expires_in": _users._TOKEN_TTL_SECONDS})

    # ===== API: 邀请码管理 (admin) =====
    # 邀请码一律由系统随机生成 (≈98 bit 熵), 不提供手填/修改码值的接口 — 防止被猜。
    @app.route("/api/invite-codes")
    def api_invite_codes_list():
        return jsonify(
            {
                "codes": _users.list_invite_codes(),
                "active": _users.count_active_invite_codes(),
            }
        )

    @app.route("/api/invite-codes", methods=["POST"])
    def api_invite_codes_create():
        data = request.get_json(silent=True) or {}
        try:
            codes = _users.create_invite_codes(
                data.get("count", 1),
                max_uses=data.get("max_uses", 1),
                note=data.get("note") or "",
                created_by=_current_user() or "",
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        # 审计只记数量与备注, 不记录邀请码本身
        _audit_event(
            "invite.generate",
            detail={
                "count": len(codes),
                "max_uses": codes[0]["max_uses"],
                "note": codes[0]["note"],
            },
        )
        return jsonify({"ok": True, "codes": codes})

    @app.route("/api/invite-codes/<code>", methods=["PUT"])
    def api_invite_codes_update(code):
        data = request.get_json(silent=True) or {}
        row = _users.update_invite_code(code, note=data.get("note"))
        if not row:
            return jsonify({"error": "邀请码不存在"}), 404
        _audit_event("invite.update", resource=str(row["id"]), detail={"note": row["note"]})
        return jsonify({"ok": True, "code": row})

    @app.route("/api/invite-codes/<code>", methods=["DELETE"])
    def api_invite_codes_revoke(code):
        row = _users.revoke_invite_code(code)
        if not row:
            return jsonify({"error": "邀请码不存在"}), 404
        _audit_event("invite.revoke", resource=str(row["id"]))
        return jsonify({"ok": True})

    # ===== API: 自助注册 (公开; 由运行时配置 registration_enabled 开关) =====
    # 防爆破: 同一客户端 IP 邀请码错误达到阈值后, 一段时间内直接拒绝 (429)。
    # 注意这只是减少噪音/负载的纵深防御 — 不可猜的保证来自邀请码本身的熵。
    _REG_FAIL_WINDOW = 600
    _reg_fail: dict[str, list[float]] = {}
    _reg_fail_lock = threading.Lock()

    def _register_blocked(ip: str) -> bool:
        limit = int(app.config.get("REGISTER_FAIL_LIMIT", 10))
        now = time.time()
        with _reg_fail_lock:
            hits = [t for t in _reg_fail.get(ip, []) if now - t < _REG_FAIL_WINDOW]
            if hits:
                _reg_fail[ip] = hits
            else:
                _reg_fail.pop(ip, None)
            return len(hits) >= limit

    def _register_fail(ip: str) -> None:
        now = time.time()
        with _reg_fail_lock:
            if len(_reg_fail) > 10_000:  # 防止海量伪造 IP 撑爆内存
                for k in list(_reg_fail):
                    _reg_fail[k] = [t for t in _reg_fail[k] if now - t < _REG_FAIL_WINDOW]
                    if not _reg_fail[k]:
                        del _reg_fail[k]
            _reg_fail.setdefault(ip, []).append(now)

    @app.route("/api/register", methods=["POST"])
    def api_register():
        cfg = _registration_cfg()
        if not auth_enabled or not cfg["enabled"]:
            return jsonify({"error": "注册已关闭, 请联系管理员开通账号"}), 403
        data = request.get_json(silent=True) or {}
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        code = data.get("invite_code") or ""
        if not re.match(r"^[A-Za-z0-9_.-]{2,32}$", username):
            return jsonify({"error": "用户名需为 2-32 位字母/数字/_/.-"}), 400
        if len(password) < 6:
            return jsonify({"error": "密码至少 6 位"}), 400
        need_code = cfg["mode"] == "invite"
        ip = getattr(g, "audit_ip", "")
        if need_code and _register_blocked(ip):
            _audit_event(
                "user.register",
                resource=username,
                status="denied",
                detail={"reason": "rate_limited"},
            )
            return jsonify({"error": "尝试次数过多, 请稍后再试"}), 429
        invite_id = None
        try:
            if need_code:
                _, invite_id = _users.register_with_invite_code(
                    code, username, password, cfg["default_role"]
                )
            else:
                _users.create_user(username, password, cfg["default_role"], must_change_pwd=False)
        except PermissionError:
            if need_code:
                _register_fail(ip)
            _audit_event(
                "user.register",
                resource=username,
                status="denied",
                detail={"reason": "invite_code"},
            )
            # 不区分 "不存在 / 已用完 / 已停用", 避免被用来探测
            return jsonify({"error": "邀请码无效或已被使用"}), 403
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        session.permanent = True
        session["user"] = username
        g.audit_user = username  # 审计记注册人本人 (而不是 anonymous)
        _audit_event(
            "user.register",
            resource=username,
            detail={"role": cfg["default_role"], "mode": cfg["mode"], "invite_id": invite_id},
        )
        return jsonify({"ok": True, "username": username, "role": cfg["default_role"]})

    def _spa_file(name: str):
        # send_from_directory 会自带 Date 头, 而 werkzeug dev server 又会补一份 →
        # 前置 nginx 报 "upstream sent duplicate header line: Date" (日志噪音)。
        # 去掉应用侧的, 由 HTTP server 层统一加 (werkzeug/gunicorn 都会加)。
        resp = send_from_directory(WEBUI_DIST, name)
        del resp.headers["Date"]
        return resp

    @app.route("/")
    def index():
        # SPA 入口 — 全部路由 fallback 到 index.html
        if (WEBUI_DIST / "index.html").is_file():
            return _spa_file("index.html")
        # 没 build 时的 fallback (开发阶段)
        return Response(
            "<h1>dbmeta Web UI</h1>"
            "<p>前端未 build. 在 <code>src/dbmeta/webui/</code> 跑 <code>npm run build</code>。</p>"
            "<p>API 见 <a href='/api/health'>/api/health</a></p>",
            mimetype="text/html",
        )

    @app.route("/webui/")
    @app.route("/webui/<path:filename>")
    def webui_static(filename: str = "index.html"):
        if not WEBUI_DIST.exists():
            abort(404, "前端未 build, 跑 npm run build")
        # SPA history 模式 fallback: /webui/login, /webui/dashboard 等前端路由 → index.html
        if not (WEBUI_DIST / filename).is_file():
            return _spa_file("index.html")
        return _spa_file(filename)

    # ===== API: health =====
    @app.route("/api/health")
    def health():
        return jsonify({"status": "ok", "version": __version__})

    # ===== API: doctor =====
    @app.route("/api/doctor")
    def doctor():
        from dbmeta.orchestrator import get_provider
        from dbmeta.pipeline import load_experts

        result = {
            "db_type": "",
            "host": "",
            "port": 0,
            "version": "",
            "db_ok": False,
            "db_error": "",
            "llm_ok": False,
            "llm_url": "",
            "llm_error": "",
            "experts_count": 0,
        }
        try:
            adapter, _meta = _resolve_adapter(request.args.get("conn"), request.args.get("db_type"))
            result["db_type"] = adapter.name
            h = adapter.health_check()
            result.update(h)
            result["db_ok"] = h.get("ok", False)
            if not result["db_ok"]:
                result["db_error"] = h.get("error", "")
        except ValueError as e:
            result["db_error"] = str(e)
        except Exception as e:
            result["db_error"] = str(e)[:200]

        try:
            url, _key, model = get_provider(os.environ.get("LLM_PROVIDER") or "auto")
            # 连通性探测: 解析成功 != 服务可达 (曾因设置页预填了本机不存在的 ollama 而误报 ok)
            host, port = _llm_endpoint(url)
            reachable, conn_err = _tcp_reachable(host, port)
            if not reachable:
                result["llm_ok"] = False
                result["llm_error"] = f"LLM 服务不可达 ({host}:{port}): {conn_err}"
            else:
                result["llm_ok"] = True
                result["llm_url"] = f"{url}  model={model}"
        except Exception as e:
            result["llm_ok"] = False
            result["llm_error"] = str(e)[:200]

        try:
            experts = load_experts()
            result["experts_count"] = len(experts)
        except Exception:
            pass

        return jsonify(result)

    # ===== API: 库列表 =====
    @app.route("/api/databases")
    def api_databases():
        db_type = request.args.get("db_type")
        try:
            adapter, _meta = _resolve_adapter(request.args.get("conn"), db_type)
        except ValueError as e:
            return jsonify({"error": str(e), "code": "BAD_REQUEST"}), 400
        try:
            result = _list_databases(db_type=db_type, adapter=adapter)
        except Exception as e:
            app.logger.warning("list databases failed: %s", e)
            payload, status = _db_error(e, "数据库列表查询")
            return jsonify(payload), status
        return jsonify(result)

    # ===== API: 单库表清单 =====
    @app.route("/api/databases/<database>/tables")
    def api_tables(database):
        db_type = request.args.get("db_type")
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return jsonify({"error": "limit 参数必须是整数", "code": "BAD_REQUEST"}), 400
        try:
            adapter, _meta = _resolve_adapter(request.args.get("conn"), db_type)
        except ValueError as e:
            return jsonify({"error": str(e), "code": "BAD_REQUEST"}), 400
        try:
            result = _list_tables(database, limit=limit, db_type=db_type, adapter=adapter)
        except Exception as e:
            app.logger.warning("list tables failed: %s", e)
            payload, status = _db_error(e, "表清单查询")
            return jsonify(payload), status
        return jsonify(result)

    # ===== API: 触发体检 =====
    @app.route("/api/report", methods=["POST"])
    def api_report():
        data = request.json or request.form
        database = (data.get("database") or "").strip()
        strategy = data.get("strategy", "parallel")
        provider = data.get("provider") or os.environ.get("LLM_PROVIDER") or "auto"
        db_type = data.get("db_type")
        no_save = _bool(data.get("no_save"), False)
        output = data.get("output", str(REPORTS_DIR))
        if not database:
            return jsonify({"error": "请提供 database 参数"}), 400
        try:
            conn_id = (data.get("conn") or "").strip() or None
            adapter, conn_meta = _resolve_adapter(conn_id, db_type)
            db_type_name = adapter.name

            # 直接调用 pipeline, progress 写日志
            result = health_check(
                database,
                strategy=strategy,
                provider=provider,
                progress=_log_progress,
                adapter=adapter,
                mcp_servers=_load_mcp_servers(),
            )
            fp = None
            if not no_save:
                try:
                    fp = write_report(
                        result,
                        database,
                        output,
                        connection=conn_meta["name"] if conn_meta else None,
                    )
                except Exception as e:
                    app.logger.warning(f"save report failed: {e}")

            _audit_event(
                "report.generate",
                resource=database,
                detail={
                    "connection": conn_meta["name"] if conn_meta else None,
                    "db_type": db_type_name,
                    "strategy": strategy,
                    "provider": provider,
                    "experts": [r.name for r in result.experts],
                    "elapsed": round(result.total_elapsed, 1),
                    "file": str(fp) if fp else None,
                },
            )
            _log.info(
                "report generated: db=%s strategy=%s elapsed=%.1fs",
                database,
                strategy,
                result.total_elapsed,
                extra={"action": "report.generate", "resource": database},
            )
            return jsonify(
                {
                    "database": database,
                    "strategy": strategy,
                    "elapsed": round(result.total_elapsed, 1),
                    "db_type": db_type_name,
                    "connection": conn_meta["name"] if conn_meta else None,
                    "experts": [
                        {
                            "name": r.name,
                            "role": r.role,
                            "elapsed": round(r.elapsed, 1),
                            "tokens": r.tokens_in + r.tokens_out,
                            "result": r.result,
                        }
                        for r in result.experts
                    ],
                    "final": result.final,
                    "file": str(fp) if fp else None,
                }
            )
        except Exception as e:
            app.logger.exception("report failed")
            return jsonify({"error": str(e), "code": "REPORT_FAILED"}), 500

    # ===== API: 报告列表 =====
    @app.route("/api/reports")
    def api_reports():
        items = []
        if REPORTS_DIR.exists():
            # 按修改时间倒序(文件名排序会把新报告排到后面, 看起来像"丢了")
            for f in sorted(
                REPORTS_DIR.glob("dbmeta_*.md"), key=lambda p: p.stat().st_mtime, reverse=True
            ):
                stat = f.stat()
                items.append(
                    {
                        "filename": f.name,
                        "database": _parse_db_from_filename(f.name),
                        "connection": _report_connection(f),
                        "size_bytes": stat.st_size,
                        "size_human": _human_size(stat.st_size),
                        "mtime": _format_time(stat.st_mtime),
                    }
                )
        return jsonify({"reports": items, "reports_dir": str(REPORTS_DIR)})

    # ===== API: 单个报告 (解析 markdown 为结构化 JSON) =====
    @app.route("/api/reports/<path:filename>")
    def api_report_get(filename):
        # 安全: 不允许路径穿越
        if "/" in filename or "\\" in filename or filename.startswith("."):
            return jsonify({"error": "非法的文件名"}), 400
        fp = REPORTS_DIR / filename
        if not fp.exists() or not fp.is_file():
            return jsonify({"error": f"报告不存在: {filename}"}), 404
        try:
            parsed = _parse_report_md(fp)
            return jsonify(parsed)
        except Exception as e:
            return jsonify({"error": f"解析失败: {e}"}), 500

    # ===== API: settings =====
    @app.route("/api/settings", methods=["GET"])
    def api_settings_get():
        settings = _load_runtime_env()
        # 回显"当前 os.environ 里是否已有可用 provider", 便于前端提示
        return jsonify(settings)

    @app.route("/api/settings", methods=["POST"])
    def api_settings_post():
        data = request.json or {}
        if not isinstance(data, dict):
            return jsonify({"error": "需要 JSON object"}), 400
        try:
            saved, cleared = _save_runtime_env(data)
            # 立即生效: 非空键写入 os.environ; 空值键从 os.environ 移除 (留空=清除)
            for k in saved:
                os.environ[k.upper()] = str(data[k]).strip()
            for k in cleared:
                os.environ.pop(k.upper(), None)
            # 审计只记录改动的键名 (值脱敏, 且不记录任何密钥内容)
            _audit_event(
                "settings.update",
                resource="runtime-config",
                detail={"saved": sorted(saved), "cleared": sorted(cleared)},
            )
            _log.info(
                "settings updated: saved=%s cleared=%s",
                sorted(saved),
                sorted(cleared),
                extra={"action": "settings.update"},
            )
            return jsonify({"ok": True, "saved": saved, "cleared": cleared})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ===== API: 问库对话 (只读 Text-to-SQL, 会话持久化) =====
    @app.route("/api/chat", methods=["POST"])
    def api_chat():
        data = request.json or {}
        question = (data.get("question") or "").strip()
        if not question:
            return jsonify({"error": "请输入问题"}), 400
        database = (data.get("database") or "").strip() or None
        conn_id = (data.get("conn") or "").strip() or None
        provider = data.get("provider") or os.environ.get("LLM_PROVIDER") or "auto"
        history = data.get("history") or []
        session_id = (data.get("session_id") or "").strip() or None
        mode = (data.get("mode") or "agent").strip().lower()
        if not isinstance(history, list):
            return jsonify({"error": "history 必须是数组"}), 400
        try:
            adapter, conn_meta = _resolve_adapter(conn_id, None)
            if database:
                check_ident(database)
        except ValueError as e:
            return jsonify({"error": str(e), "code": "BAD_REQUEST"}), 400

        # 会话: 无 session_id 则新建 (标题取首问); 问题先落库
        conn_name = conn_meta["name"] if conn_meta else None
        if not session_id:
            session_id = _chatstore.create_session(question, conn_id, conn_name, database)["id"]
        _chatstore.add_message(session_id, "user", question)

        try:
            if mode == "agent":
                result = _chat.ask_agent(
                    question,
                    adapter,
                    database=database,
                    conn_name=conn_name,
                    history=history,
                    provider=provider,
                    mcp_servers=_load_mcp_servers(),
                )
            else:
                result = _chat.ask(
                    question,
                    adapter,
                    database=database,
                    conn_name=conn_name,
                    history=history,
                    provider=provider,
                )
            result["connection"] = conn_name
            result["database"] = database
            result["session_id"] = session_id
            result["mode"] = mode
            _chatstore.add_message(
                session_id,
                "assistant",
                result.get("answer") or result.get("error") or "(空)",
                sql=result.get("sql"),
                row_count=result.get("row_count_total"),
                trajectory=result.get("trajectory"),
            )
            _audit_event(
                "chat.ask",
                resource=database or conn_name,
                detail={
                    "mode": mode,
                    "connection": conn_name,
                    "question": question[:200],
                    "sql": (result.get("sql") or "")[:500],
                    "tool_calls": result.get("tool_calls_count"),
                    "row_count": result.get("row_count_total"),
                    "session_id": session_id,
                },
            )
            return jsonify(result)
        except _sqlguard.SQLRejected as e:
            _chatstore.add_message(session_id, "assistant", f"已拒绝不安全的查询: {e}")
            _audit_event(
                "chat.ask",
                resource=database or conn_name,
                status="rejected",
                detail={"mode": mode, "question": question[:200], "reason": str(e)},
            )
            return jsonify(
                {
                    "error": f"已拒绝不安全的查询: {e}",
                    "code": "SQL_REJECTED",
                    "session_id": session_id,
                }
            ), 400
        except Exception as e:
            app.logger.exception("chat failed")
            _chatstore.add_message(session_id, "assistant", f"出错了: {e}")
            return jsonify({"error": str(e), "code": "CHAT_FAILED", "session_id": session_id}), 500

    # ===== API: 拉取 provider 的可用模型列表 (设置页模型下拉) =====
    @app.route("/api/llm/models", methods=["POST"])
    def api_llm_models():
        data = request.json or {}
        provider = (data.get("provider") or os.environ.get("LLM_PROVIDER") or "auto").strip()
        base_url = (data.get("base_url") or "").strip()
        api_key = (data.get("api_key") or "").strip()
        try:
            url, key, _model = _get_provider(provider)
            if base_url:
                url = base_url
            if api_key:
                key = api_key
            client = OpenAI(base_url=url, api_key=key, timeout=15)
            models = sorted(m.id for m in client.models.list() if getattr(m, "id", None))
            return jsonify({"models": models, "base_url": url})
        except Exception as e:
            return jsonify({"error": f"获取模型列表失败: {str(e)[:200]}"}), 502

    # ===== API: 问库任务 (SSE 流式 + 取消) =====
    _chat_tasks: dict[str, dict] = {}
    _chat_tasks_lock = threading.Lock()

    def _task_push(tid: str, ev: dict) -> None:
        with _chat_tasks_lock:
            _chat_tasks[tid]["events"].append(ev)

    def _task_drain(tid: str, idx: int) -> tuple[list[dict], int]:
        with _chat_tasks_lock:
            buf = _chat_tasks[tid]["events"]
            evs = buf[idx:]
            return evs, len(buf)

    def _run_chat_task(tid: str, payload: dict) -> None:
        task = _chat_tasks[tid]
        question = payload["question"]
        cancel_event: threading.Event = task["cancel"]
        provider = payload.get("provider") or os.environ.get("LLM_PROVIDER") or "auto"
        conn_name: str | None = None
        database: str | None = payload.get("database") or None
        # 后台线程没有 Flask app context, 用户/IP/request_id 必须在启动线程前捕获
        audit_user = payload.get("audit_user")
        audit_ip = payload.get("audit_ip")
        audit_rid = payload.get("audit_rid")
        # 语义检索记忆 (混合评分: 关键词 + 向量; 不可用时退化为最近记忆)
        memories = []
        try:
            memories = _memory.retrieve_memories(
                question, conn_id=payload.get("conn"), database=database
            )
        except Exception:
            memories = []
        try:
            adapter, conn_meta = _resolve_adapter(payload.get("conn"), None)
            database = payload.get("database") or None
            if database:
                check_ident(database)
            conn_name = conn_meta["name"] if conn_meta else None

            # 上下文压缩: 未摘要覆盖的近期消息超过阈值时, 先滚动压缩为摘要
            summary = None
            try:
                state = _chatstore.get_summary_state(tid)
                sess = _chatstore.get_session(tid)
                all_msgs = (sess or {}).get("messages") or []
                recent = [m for m in all_msgs if m["id"] > (state["upto"] or 0)]
                if len(recent) >= _COMPACTION_THRESHOLD:
                    older = recent[:-_COMPACTION_KEEP]
                    summary = _chat.compact(state["summary"], older, provider=provider)
                    _chatstore.set_summary(tid, summary, older[-1]["id"])
                    _task_push(
                        tid, {"type": "progress", "msg": f"ℹ 上下文已压缩 ({len(older)} 条 → 摘要)"}
                    )
            except Exception:
                summary = None  # 压缩失败不影响对话

            # 记忆检索: 语义/关键词混合 (memory.py)
            try:
                memories = _memory.retrieve_memories(
                    question, conn_id=payload.get("conn"), database=database
                )
            except Exception:
                memories = []

            result = _chat.ask_agent(
                question,
                adapter,
                database=database,
                conn_name=conn_name,
                history=[{"role": m["role"], "content": m["content"]} for m in recent[-6:]]
                if summary
                else payload.get("history") or [],
                provider=provider,
                mcp_servers=_load_mcp_servers(),
                memories=memories,
                is_cancelled=cancel_event.is_set,
                summary=summary,
                progress=lambda msg, error=False: _task_push(
                    tid, {"type": "progress", "msg": msg, "error": bool(error)}
                ),
            )
            result["connection"] = conn_name
            result["database"] = database
            result["session_id"] = tid
            result["mode"] = "agent"
            _chatstore.add_message(
                tid,
                "assistant",
                result.get("answer") or "(空)",
                sql=result.get("sql"),
                row_count=result.get("row_count_total"),
                trajectory=result.get("trajectory"),
            )
            if result.get("ok"):
                try:
                    n = _memory.remember(
                        question,
                        result.get("answer") or "",
                        conn_id=payload.get("conn"),
                        database=database,
                        session_id=tid,
                        provider=provider,
                    )
                    if n:
                        _task_push(tid, {"type": "progress", "msg": f"ℹ 已提取 {n} 条长期记忆"})
                except Exception:
                    pass  # 记忆提取失败不影响主流程
            with _chat_tasks_lock:
                task["status"] = "done" if result.get("ok") else "error"
                task["result"] = result
                task["error"] = None if result.get("ok") else result.get("error") or "未知错误"
            _audit.record(
                "chat.task",
                user=audit_user,
                ip=audit_ip,
                resource=conn_name or database,
                status="ok" if result.get("ok") else "fail",
                detail={
                    "session_id": tid,
                    "question": question[:200],
                    "sql": (result.get("sql") or "")[:500],
                    "tool_calls": result.get("tool_calls_count"),
                    "memories_used": len(memories),
                    "provider": provider,
                },
                request_id=audit_rid,
            )
        except _chat.ChatCancelled:
            _chatstore.add_message(tid, "assistant", "（已取消）")
            with _chat_tasks_lock:
                task["status"] = "cancelled"
            _task_push(tid, {"type": "cancelled"})
            _audit.record(
                "chat.task",
                user=audit_user,
                ip=audit_ip,
                resource=database or conn_name,
                status="cancelled",
                detail={"session_id": tid, "question": question[:200]},
                request_id=audit_rid,
            )
        except Exception as e:
            app.logger.exception("chat task failed")
            _chatstore.add_message(tid, "assistant", f"出错了: {e}")
            with _chat_tasks_lock:
                task["status"] = "error"
                task["error"] = str(e)[:300]
            _task_push(tid, {"type": "error", "error": str(e)[:300]})
            _audit.record(
                "chat.task",
                user=audit_user,
                ip=audit_ip,
                resource=database or conn_name,
                status="error",
                detail={"session_id": tid, "question": question[:200], "error": str(e)[:300]},
                request_id=audit_rid,
            )

    def _resolve_chat_target(payload: dict):
        """校验并解析 adapter (供任务线程前使用); 失败返回 (None, 错误响应)。"""
        database = (payload.get("database") or "").strip() or None
        conn_id = (payload.get("conn") or "").strip() or None
        try:
            adapter, conn_meta = _resolve_adapter(conn_id, None)
            if database:
                check_ident(database)
            return adapter, conn_meta, database
        except ValueError as e:
            return None, None, (jsonify({"error": str(e), "code": "BAD_REQUEST"}), 400)

    @app.route("/api/chat/start", methods=["POST"])
    def api_chat_start():
        payload = request.json or {}
        question = (payload.get("question") or "").strip()
        if not question:
            return jsonify({"error": "请输入问题"}), 400
        payload["question"] = question
        adapter, conn_meta, database = _resolve_chat_target(payload)
        if adapter is None:
            _, _, err = _resolve_chat_target(payload)
            return err
        conn_name = conn_meta["name"] if conn_meta else None
        conn_id = (payload.get("conn") or "").strip() or None
        # task_id = 会话 id (消息直接落库到该会话)
        tid = _chatstore.create_session(
            question[:60], conn_id=conn_id, conn_name=conn_name, database=database
        )["id"]
        with _chat_tasks_lock:
            _chat_tasks[tid] = {
                "status": "running",
                "events": [],
                "result": None,
                "error": None,
                "cancel": threading.Event(),
                "created_at": time.time(),
                "question": question,
            }
        _chatstore.add_message(tid, "user", question)
        # 线程句柄存进任务字典: 测试等它 join, 避免孤儿线程的收尾写入 (审计/会话)
        # 落进下一个测试的临时库 (曾致 test_audit_purge 偶发失败, Jenkins #100)
        th = threading.Thread(
            target=_run_chat_task,
            args=(
                tid,
                {
                    **payload,
                    "database": database,
                    "audit_user": getattr(g, "audit_user", None),
                    "audit_ip": getattr(g, "audit_ip", None),
                    "audit_rid": getattr(g, "request_id", None),
                },
            ),
            daemon=True,
            name=f"chat-{tid}",
        )
        with _chat_tasks_lock:
            _chat_tasks[tid]["thread"] = th
        th.start()
        return jsonify({"task_id": tid})

    @app.route("/api/chat/stream/<tid>")
    def api_chat_stream(tid):
        idx = int(request.args.get("idx", 0))

        def gen():
            nonlocal_idx = idx
            idle = 0.0
            while True:
                with _chat_tasks_lock:
                    task = _chat_tasks.get(tid)
                if task is None:
                    yield 'data: {"type": "error", "error": "任务不存在"}\n\n'
                    return
                evs, new_idx = _task_drain(tid, nonlocal_idx)
                nonlocal_idx = new_idx
                for ev in evs:
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if evs:
                    idle = 0.0
                status = task["status"]
                if status in ("done", "error", "cancelled"):
                    final = {"type": status}
                    if status == "done":
                        final["result"] = task["result"]
                    elif status == "error":
                        final["error"] = task["error"]
                    yield f"data: {json.dumps(final, ensure_ascii=False)}\n\n"
                    return
                # 心跳 (每 15s), 防 nginx/代理断开
                idle += 0.3
                if idle >= 15:
                    yield ": ping\n\n"
                    idle = 0.0
                time.sleep(0.3)

        resp = Response(gen(), mimetype="text/event-stream")
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp

    @app.route("/api/chat/cancel/<tid>", methods=["POST"])
    def api_chat_cancel(tid):
        with _chat_tasks_lock:
            task = _chat_tasks.get(tid)
            if task is None:
                return jsonify({"error": "任务不存在"}), 404
            task["cancel"].set()
        return jsonify({"ok": True})

    # ===== API: 问库会话管理 =====
    @app.route("/api/chat/sessions")
    def api_chat_sessions():
        return jsonify({"sessions": _chatstore.list_sessions()})

    @app.route("/api/chat/sessions/<sid>")
    def api_chat_session_get(sid):
        s = _chatstore.get_session(sid)
        if s is None:
            return jsonify({"error": "会话不存在"}), 404
        return jsonify(s)

    @app.route("/api/chat/sessions/<sid>", methods=["DELETE"])
    def api_chat_session_delete(sid):
        if not _chatstore.delete_session(sid):
            return jsonify({"error": "会话不存在"}), 404
        return jsonify({"ok": True})

    # ===== API: 外部 MCP server 管理 (问库对话可挂载扩展工具) =====
    @app.route("/api/mcp/servers")
    def api_mcp_servers():
        return jsonify({"servers": _load_mcp_servers()})

    @app.route("/api/mcp/servers", methods=["POST"])
    def api_mcp_servers_post():
        data = request.json or {}
        if not isinstance(data, dict):
            return jsonify({"error": "需要 JSON object"}), 400
        name = (data.get("name") or "").strip()
        command = (data.get("command") or "").strip()
        if not name or not command:
            return jsonify({"error": "名称与命令不能为空"}), 400
        args = data.get("args") or []
        if isinstance(args, str):
            args = [a for a in args.split() if a]
        if not isinstance(args, list):
            return jsonify({"error": "args 必须是数组"}), 400
        env = data.get("env") or {}
        if not isinstance(env, dict):
            return jsonify({"error": "env 必须是对象"}), 400
        entry = {
            "id": (data.get("id") or "").strip() or secrets.token_hex(4),
            "name": name,
            "command": command,
            "args": [str(a) for a in args],
            "env": {str(k): str(v) for k, v in env.items()},
            "enabled": bool(data.get("enabled", True)),
        }
        servers = _load_mcp_servers()
        for i, s in enumerate(servers):
            if s.get("id") == entry["id"]:
                servers[i] = entry
                break
        else:
            servers.append(entry)
        try:
            _save_mcp_servers(servers)
        except Exception as e:
            return jsonify({"error": f"保存失败: {e}"}), 500
        _audit_event(
            "mcp.upsert",
            resource=entry["name"],
            detail={
                "id": entry["id"],
                "command": entry["command"],
                "args": entry["args"],
                "enabled": entry["enabled"],
            },
        )
        return jsonify({"ok": True, "server": entry})

    @app.route("/api/mcp/servers/<sid>", methods=["DELETE"])
    def api_mcp_servers_delete(sid):
        servers = _load_mcp_servers()
        remaining = [s for s in servers if s.get("id") != sid]
        if len(remaining) == len(servers):
            return jsonify({"error": "MCP 服务不存在"}), 404
        try:
            _save_mcp_servers(remaining)
        except Exception as e:
            return jsonify({"error": f"保存失败: {e}"}), 500
        removed = next((s for s in servers if s.get("id") == sid), {})
        _audit_event(
            "mcp.delete",
            resource=removed.get("name") or sid,
            detail={"id": sid, "command": removed.get("command")},
        )
        return jsonify({"ok": True})

    @app.route("/api/mcp/servers/test", methods=["POST"])
    def api_mcp_servers_test():
        """启动一次 MCP server, 握手并列出工具 (验证配置是否可用)。"""
        data = request.json or {}
        command = (data.get("command") or "").strip()
        if not command:
            return jsonify({"ok": False, "error": "命令不能为空"}), 400
        args = data.get("args") or []
        if isinstance(args, str):
            args = [a for a in args.split() if a]
        env = data.get("env") or {}
        if not isinstance(env, dict):
            return jsonify({"ok": False, "error": "env 必须是对象"}), 400
        from dbmeta.mcp_client import MCPStdioClient

        client = MCPStdioClient(
            name=(data.get("name") or "test").strip(),
            command=command,
            args=[str(a) for a in args],
            env=env,
        )
        try:
            client.start(timeout=12)
            tools = client.list_tools(timeout=12)
            return jsonify(
                {
                    "ok": True,
                    "server_info": client.server_info,
                    "tools": [
                        {"name": t["name"], "description": t.get("description", "")[:120]}
                        for t in tools
                    ],
                }
            )
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:300]})
        finally:
            client.close()

    # ===== API: 审计日志查询/导出 =====
    @app.route("/api/audit")
    def api_audit():
        """查询审计记录 (支持 action/user/时间过滤, 分页)。"""
        try:
            limit = int(request.args.get("limit", 100))
            offset = int(request.args.get("offset", 0))
        except (TypeError, ValueError):
            return jsonify({"error": "limit/offset 必须是整数"}), 400
        since = request.args.get("since")
        rows = _audit.query(
            action=request.args.get("action"),
            user=request.args.get("user"),
            since=float(since) if since else None,
            limit=limit,
            offset=offset,
        )
        total = _audit.count(action=request.args.get("action"), user=request.args.get("user"))
        return jsonify({"entries": rows, "total": total, "limit": limit, "offset": offset})

    @app.route("/api/audit/export")
    def api_audit_export():
        """导出 CSV。"""
        csv_text = _audit.export_csv(
            action=request.args.get("action"),
            user=request.args.get("user"),
            limit=int(request.args.get("limit", 5000)),
        )
        return Response(
            csv_text,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="dbmeta-audit.csv"'},
        )

    # ===== API: 记忆库管理 (查看/搜索/删除/清空) =====
    @app.route("/api/memories")
    def api_memories_list():
        conn_id = request.args.get("conn_id")
        database = request.args.get("database")
        q = request.args.get("q")
        try:
            limit = int(request.args.get("limit", 500))
        except (TypeError, ValueError):
            return jsonify({"error": "limit 必须是整数"}), 400
        rows = _chatstore.list_memories(
            conn_id=conn_id or None, database=database or None, q=q or None, limit=limit
        )
        return jsonify({"memories": rows, "total": len(rows)})

    @app.route("/api/memories/<int:mid>", methods=["DELETE"])
    def api_memories_delete(mid):
        if not _chatstore.delete_memory(mid):
            return jsonify({"error": "记忆不存在"}), 404
        _audit_event("memory.delete", resource=str(mid))
        return jsonify({"ok": True})

    @app.route("/api/memories/clear", methods=["POST"])
    def api_memories_clear():
        data = request.json or {}
        conn_id = (data.get("conn_id") or "").strip() or None
        n = _chatstore.clear_memories(conn_id)
        _audit_event("memory.clear", resource=conn_id or "all", detail={"deleted": n})
        return jsonify({"ok": True, "deleted": n})

    # ===== API: 连接管理 (多 MySQL / 多 PostgreSQL) =====
    @app.route("/api/connections", methods=["GET"])
    def api_connections_get():
        conns = _load_connections()
        # 连接列表所有角色可读 (各页面用它填「连接选择器」), 但数据库密码只给能编辑连接的角色
        if _current_role() not in ("admin", "editor"):
            conns = [dict(c, password="******") if c.get("password") else c for c in conns]
        return jsonify({"connections": conns})

    @app.route("/api/connections", methods=["POST"])
    def api_connections_post():
        data = request.json or {}
        if not isinstance(data, dict):
            return jsonify({"error": "需要 JSON object"}), 400
        try:
            conn = _validate_connection(data)
        except ValueError as e:
            return jsonify({"error": str(e), "code": "BAD_REQUEST"}), 400
        conns = _load_connections()
        for i, c in enumerate(conns):
            if c.get("id") == conn["id"]:
                conns[i] = conn
                break
        else:
            if any(c.get("name") == conn["name"] for c in conns):
                return (
                    jsonify({"error": f"同名连接已存在: {conn['name']}", "code": "BAD_REQUEST"}),
                    400,
                )
            conns.append(conn)
        try:
            _save_connections(conns)
        except Exception as e:
            return jsonify({"error": f"保存失败: {e}"}), 500
        _audit_event(
            "connection.upsert",
            resource=conn["name"],
            detail={
                "id": conn["id"],
                "db_type": conn["db_type"],
                "host": conn["host"],
                "port": conn["port"],
                "user": conn["user"],
            },
        )
        return jsonify({"ok": True, "connection": conn})

    @app.route("/api/connections/test", methods=["POST"])
    def api_connections_test():
        data = request.json or {}
        if not isinstance(data, dict):
            return jsonify({"error": "需要 JSON object"}), 400
        try:
            conn = _validate_connection(data)
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        try:
            a = get_adapter(config=conn)
            health = a.health_check()
            _audit_event(
                "connection.test",
                resource=conn.get("name") or conn.get("host"),
                status="ok" if health.get("ok") else "fail",
                detail={
                    "db_type": conn["db_type"],
                    "host": conn["host"],
                    "port": conn["port"],
                    "version": health.get("version"),
                    "error": health.get("error"),
                },
            )
            return jsonify(health)
        except Exception as e:
            _audit_event(
                "connection.test",
                resource=conn.get("host"),
                status="error",
                detail={"error": str(e)[:200]},
            )
            return jsonify({"ok": False, "error": str(e)[:200]})

    @app.route("/api/connections/<cid>", methods=["DELETE"])
    def api_connections_delete(cid):
        conns = _load_connections()
        remaining = [c for c in conns if c.get("id") != cid]
        if len(remaining) == len(conns):
            return jsonify({"error": f"连接不存在: {cid}"}), 404
        try:
            _save_connections(remaining)
        except Exception as e:
            return jsonify({"error": f"保存失败: {e}"}), 500
        removed = next((c for c in conns if c.get("id") == cid), {})
        _audit_event(
            "connection.delete",
            resource=removed.get("name") or cid,
            detail={"id": cid, "host": removed.get("host"), "port": removed.get("port")},
        )
        return jsonify({"ok": True})

    return app


def _log_progress(msg: str, error: bool = False) -> None:
    """web 端用: 写 stderr"""
    import sys

    print(f"  {msg}", file=sys.stderr if error else sys.stdout, flush=True)


def _parse_db_from_filename(name: str) -> str:
    # dbmeta_<db>_<ts>.md，ts = YYYYMMDD_HHMMSS；库名本身可能含下划线(如 ma20_stock)
    stem = name.rsplit(".", 1)[0]
    if not stem.startswith("dbmeta_"):
        return ""
    body = stem[len("dbmeta_") :]
    m = re.match(r"^(.*)_\d{8}_\d{6}$", body)
    return m.group(1) if m else body


def _human_size(b: int) -> str:
    if b < 1024:
        return f"{b} B"
    if b < 1024**2:
        return f"{b / 1024:.1f} KB"
    if b < 1024**3:
        return f"{b / 1024 / 1024:.1f} MB"
    return f"{b / 1024 / 1024 / 1024:.2f} GB"


def _format_time(t: float) -> str:
    import datetime

    return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")


def _parse_report_md(fp: Path) -> dict:
    """解析 dbmeta_<db>_<ts>.md 为结构化 JSON (供前端展示)"""
    text = fp.read_text(encoding="utf-8")
    lines = text.splitlines()

    database = ""
    strategy = ""
    elapsed = 0.0
    generated_at = ""
    experts: list[dict] = []
    final = ""

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("# ") and not database:
            database = line[2:].split(" ")[0]
            i += 1
            continue
        if "生成时间" in line or "策略" in line or "总耗时" in line:
            # 同一行内多个键值对
            parts = [p.strip() for p in line.split("**")[1:] if "**" in line]
            for j in range(0, len(parts), 2):
                if j + 1 >= len(parts):
                    break
                k, v = parts[j], parts[j + 1]
                if "生成时间" in k:
                    generated_at = v.strip()
                elif "策略" in k:
                    strategy = v.strip()
                elif "总耗时" in k:
                    try:
                        elapsed = float(v.rstrip("s").strip())
                    except ValueError:
                        pass
            i += 1
            continue
        if line.startswith("### "):
            # 专家标题: ### 容量专家（executor，4.2s，1830 tokens）
            title = line[4:]
            inner = title.split("（", 1)
            if len(inner) == 2:
                name = inner[0].strip()
                rest = inner[1].rstrip("）")
                role_elapsed_tokens = [p.strip() for p in rest.split("，")]
                role = role_elapsed_tokens[0] if role_elapsed_tokens else ""
                elapsed_s = 0.0
                tokens = 0
                for p in role_elapsed_tokens[1:]:
                    if p.endswith("s"):
                        try:
                            elapsed_s = float(p.rstrip("s"))
                        except ValueError:
                            pass
                    elif "tokens" in p:
                        try:
                            tokens = int(p.replace("tokens", "").strip())
                        except ValueError:
                            pass
                # 收集正文直到下一个 ## / ###
                j = i + 1
                body = []
                while (
                    j < len(lines)
                    and not lines[j].startswith("## ")
                    and not lines[j].startswith("### ")
                ):
                    body.append(lines[j])
                    j += 1
                experts.append(
                    {
                        "name": name,
                        "role": role,
                        "elapsed": elapsed_s,
                        "tokens": tokens,
                        "result": "\n".join(body).strip(),
                    }
                )
                i = j
                continue
        if line.startswith("## 最终报告"):
            final = "\n".join(lines[i + 1 :]).strip()
            i = len(lines)
            break
        i += 1

    return {
        "filename": fp.name,
        "database": database,
        "strategy": strategy,
        "elapsed": elapsed,
        "generated_at": generated_at,
        "experts": experts,
        "final": final,
        "raw": text,
    }


def _load_runtime_env() -> dict:
    if not RUNTIME_ENV.exists():
        return {}
    out = {}
    for line in RUNTIME_ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _save_runtime_env(data: dict) -> tuple[list[str], list[str]]:
    """合并/删除运行时配置。值非空 → 设置; 值为空字符串 → 删除该键 (留空=清除)。

    返回 (saved_keys, cleared_keys)。
    """
    existing = _load_runtime_env() if RUNTIME_ENV.exists() else {}
    saved: list[str] = []
    cleared: list[str] = []
    for k, v in data.items():
        key = str(k).strip()
        if not key:
            continue
        val = str(v).strip()
        if val:
            existing[key] = val
            saved.append(key)
        elif key in existing:
            del existing[key]
            cleared.append(key)
    RUNTIME_ENV.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# dbmeta runtime config (set via Web UI {Path(__file__).name})", ""]
    for k, v in existing.items():
        lines.append(f"{k}={v}")
    RUNTIME_ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return saved, cleared


def run():
    """CLI 入口: dbmeta-web"""
    import argparse

    use_utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", default=5008, type=int)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    app = create_app()
    print("=== dbmeta Web UI ===")
    print(f"  访问: http://{args.host}:{args.port}")
    print(f"  报告目录: {REPORTS_DIR}")
    auth_enabled = _bool(os.environ.get("DBMETA_AUTH_ENABLED"), True)
    if not auth_enabled:
        print("  [WARN] 认证已关闭 (DBMETA_AUTH_ENABLED=0)")
    elif not os.environ.get("DBMETA_AUTH_PASSWORD"):
        print(
            f"  [WARN] 使用默认账号 {DEFAULT_AUTH_USER}/{DEFAULT_AUTH_PASSWORD}, "
            "生产环境请设置 DBMETA_AUTH_USER / DBMETA_AUTH_PASSWORD / DBMETA_SECRET_KEY"
        )
    if not WEBUI_DIST.exists():
        print("  [WARN] 前端未 build, 访问 /api/health 验证")
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    run()
