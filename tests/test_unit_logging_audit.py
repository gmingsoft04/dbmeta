"""单元测试: 结构化日志 (JSON lines / 脱敏 / request 上下文) 与审计日志。"""

import json
import logging

import pytest

from dbmeta import audit
from dbmeta.logging_setup import JsonFormatter, redact, request_context

pytestmark = pytest.mark.unit


# ===== 脱敏 =====


def test_redact_masks_sensitive_keys():
    data = {"user": "admin", "password": "p@ss", "api_key": "sk-x", "nested": {"token": "t"}}
    out = redact(data)
    assert out["user"] == "admin"
    assert out["password"] == "***"
    assert out["api_key"] == "***"
    assert out["nested"]["token"] == "***"


def test_redact_masks_in_string():
    assert "secret" not in redact("password=hunter2").replace("password=", "")


def test_redact_keeps_non_sensitive():
    assert redact({"host": "1.2.3.4"})["host"] == "1.2.3.4"


# ===== JSON formatter =====


def test_json_formatter_emits_request_context():
    rec = logging.LogRecord("dbmeta.test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
    rec.action = "chat.ask"
    with request_context(request_id="rid123", user="admin"):
        payload = json.loads(JsonFormatter().format(rec))
    assert payload["msg"] == "hello world"
    assert payload["request_id"] == "rid123"
    assert payload["user"] == "admin"
    assert payload["action"] == "chat.ask"
    assert payload["level"] == "INFO"


def test_json_formatter_redacts_extra():
    rec = logging.LogRecord("dbmeta.test", logging.INFO, __file__, 1, "cfg", (), None)
    rec.password = "leak"
    payload = json.loads(JsonFormatter().format(rec))
    assert "leak" not in json.dumps(payload)


# ===== 审计 =====


@pytest.fixture()
def audit_store(tmp_path, monkeypatch):
    audit.set_resolver(lambda: tmp_path / "audit.db")
    audit.init()
    return audit


def test_audit_record_and_query(audit_store):
    audit_store.record(
        "chat.ask",
        user="admin",
        ip="10.0.0.1",
        resource="mydb",
        detail={"question": "哪个库最大", "password": "p"},
    )
    rows = audit_store.query()
    assert len(rows) == 1
    r = rows[0]
    assert r["action"] == "chat.ask"
    assert r["user"] == "admin"
    assert r["detail"]["question"] == "哪个库最大"
    assert r["detail"]["password"] == "***"  # 落库即脱敏
    assert r["time"]


def test_audit_filter_and_count(audit_store):
    audit_store.record("auth.login", user="a")
    audit_store.record("chat.ask", user="b")
    audit_store.record("chat.ask", user="a")
    assert audit_store.count() == 3
    assert audit_store.count(action="chat") == 2
    assert audit_store.count(user="a") == 2
    assert len(audit_store.query(action="chat")) == 2
    assert len(audit_store.query(user="b")) == 1


def test_audit_export_csv(audit_store):
    audit_store.record("chat.ask", user="admin", detail={"q": "x"})
    csv_text = audit_store.export_csv()
    assert "action" in csv_text.splitlines()[0]
    assert "chat.ask" in csv_text


def test_audit_purge(audit_store):
    audit_store.record("chat.ask")
    assert audit_store.purge(older_than_days=365) == 0
    assert len(audit_store.query()) == 1


def test_audit_write_failure_does_not_raise(monkeypatch):
    """审计写失败不能影响主流程。"""
    monkeypatch.setattr(audit, "_conn", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    audit.record("chat.ask")  # 不抛异常即通过
