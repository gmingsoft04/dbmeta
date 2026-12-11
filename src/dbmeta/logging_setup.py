"""
dbmeta.logging_setup — 结构化日志 (JSON lines) + request-id + 敏感信息脱敏

用法 (web 入口):
    from dbmeta.logging_setup import setup_logging, request_context
    setup_logging()
    with request_context(user="admin", request_id="abc"):
        log.info("...", extra={"action": "chat"})

环境变量:
    DBMETA_LOG_FORMAT  json(默认) | text
    DBMETA_LOG_LEVEL   DEBUG/INFO/WARNING/ERROR (默认 INFO)
    DBMETA_LOG_FILE    可选, 同时写文件 (JSON lines)
    DBMETA_LOG_SENSITIVE  额外敏感关键词, 逗号分隔

脱敏: password / api_key / token / secret / authorization / cookie 等键的值
在日志与审计详情中一律替换为 ***。
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any

_SENSITIVE_KEYS = {
    "password",
    "passwd",
    "pwd",
    "api_key",
    "apikey",
    "api-key",
    "token",
    "secret",
    "authorization",
    "cookie",
    "session",
    "private_key",
    "access_key",
    "secret_key",
}

_ctx = threading.local()
_configured = False


def _extra_sensitive() -> set[str]:
    raw = os.environ.get("DBMETA_LOG_SENSITIVE", "")
    return {k.strip().lower() for k in raw.split(",") if k.strip()}


def sensitive_keys() -> set[str]:
    return _SENSITIVE_KEYS | _extra_sensitive()


def redact(value: Any, _depth: int = 0) -> Any:
    """递归脱敏: 敏感键的值替换为 ***; 字符串里的 password=xxx 形式也脱敏。"""
    if _depth > 6:
        return "<...>"
    keys = sensitive_keys()
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k).strip().lower() in keys:
                out[k] = "***"
            else:
                out[k] = redact(v, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v, _depth + 1) for v in value]
    if isinstance(value, str):
        s = value
        for k in keys:
            s = re.sub(rf"({k}\s*[=:]\s*)\S+", r"\1***", s, flags=re.IGNORECASE)
        return s
    return value


def current_context() -> dict:
    return dict(getattr(_ctx, "data", {}))


@contextmanager
def request_context(**fields):
    """线程局部上下文 (request_id / user / ip 等), 供日志与审计自动带上。"""
    prev = getattr(_ctx, "data", {})
    data = {**prev, **{k: v for k, v in fields.items() if v is not None}}
    _ctx.data = data
    try:
        yield data
    finally:
        _ctx.data = prev


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


class JsonFormatter(logging.Formatter):
    """一行一个 JSON 的日志格式 (便于采集/检索)。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created))
            + f".{int(record.msecs):03d}",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update(current_context())
        for key in ("action", "resource", "status", "duration_ms", "provider", "model", "tool"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(redact(payload), ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ctx = current_context()
        rid = ctx.get("request_id") or "-"
        user = ctx.get("user") or "-"
        base = f"{time.strftime('%H:%M:%S')} {record.levelname:<7} {record.name:<24} rid={rid} user={user} {record.getMessage()}"
        extra = {
            k: v
            for k, v in (
                ("action", getattr(record, "action", None)),
                ("resource", getattr(record, "resource", None)),
                ("status", getattr(record, "status", None)),
            )
            if v is not None
        }
        if extra:
            base += " " + " ".join(f"{k}={v}" for k, v in extra.items())
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def setup_logging(level: str | None = None, fmt: str | None = None) -> logging.Logger:
    """配置根日志 (幂等)。返回 app logger。"""
    global _configured
    lvl = (level or os.environ.get("DBMETA_LOG_LEVEL") or "INFO").upper()
    fmt = (fmt or os.environ.get("DBMETA_LOG_FORMAT") or "json").lower()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(getattr(logging, lvl, logging.INFO))

    log_file = os.environ.get("DBMETA_LOG_FILE")
    if log_file:
        try:
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(JsonFormatter())
            root.addHandler(fh)
        except OSError:
            pass

    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    _configured = True
    return logging.getLogger("dbmeta")


def get_logger(name: str = "dbmeta") -> logging.Logger:
    if not _configured:
        setup_logging()
    return logging.getLogger(name)
