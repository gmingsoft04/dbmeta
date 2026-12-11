"""单元测试: 问库任务流 (start / SSE / cancel) — mock ask_agent, 无网络。"""

import json
import threading
import time

import pytest

pytest.importorskip("flask", reason="需要 [web] 可选依赖 (flask + flask-cors)")

from dbmeta import chat, web  # noqa: E402
from dbmeta.web import create_app  # noqa: E402

pytestmark = pytest.mark.unit


class _FakeAdapter:
    name = "mysql"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "RUNTIME_ENV", tmp_path / ".env.runtime")
    monkeypatch.setenv("DBMETA_AUTH_ENABLED", "0")
    monkeypatch.setattr(
        web, "_resolve_adapter", lambda conn, dbt: (_FakeAdapter(), {"name": "测试"})
    )
    a = create_app()
    a.config.update(TESTING=True)
    return a.test_client()


def _start(client, question="测试问题", conn="c1"):
    return client.post("/api/chat/start", json={"question": question, "conn": conn})


def _join_task(tid, timeout=10):
    """等任务线程真正退出 (线程名 chat-<tid>, 由 web.api_chat_start 命名)。

    不等的话, 测试结束后 monkeypatch 还原, 孤儿线程会调用真实的 ask_agent
    (LLM 连接失败), 其收尾写入会落进**后续测试**的临时审计库,
    造成跨测试污染 (曾致 test_audit_purge 在 CI 偶发失败, Jenkins #100)。
    join 返回即保证线程内所有写入 (含审计, 它是线程的最后一步) 已完成。
    线程若已退出则 enumerate 里找不到, 直接返回。
    """
    th = next((t for t in threading.enumerate() if t.name == f"chat-{tid}"), None)
    if th is not None:
        th.join(timeout=timeout)


def test_start_creates_task_and_session(client, monkeypatch):
    monkeypatch.setattr(
        chat,
        "ask_agent",
        lambda q, a, **kw: {"ok": True, "answer": "答", "trajectory": [], "elapsed": 0.1},
    )
    r = _start(client)
    assert r.status_code == 200
    tid = r.get_json()["task_id"]
    # 会话已创建 (user 消息已落库)
    s = client.get(f"/api/chat/sessions/{tid}").get_json()
    assert s["messages"][0]["role"] == "user"
    _join_task(tid)


def test_stream_delivers_progress_and_result(client, monkeypatch):
    def fake_ask(q, a, progress=None, **kw):
        if progress:
            progress("第1步: 取数")
            progress("第2步: 分析", error=True)
        return {"ok": True, "answer": "结论A", "trajectory": [{"iter": 1}], "elapsed": 1}

    monkeypatch.setattr(chat, "ask_agent", fake_ask)
    tid = _start(client).get_json()["task_id"]
    # 等任务线程完成
    deadline = time.time() + 10
    while time.time() < deadline:
        s = client.get(f"/api/chat/sessions/{tid}").get_json()
        if len(s["messages"]) >= 2:
            break
        time.sleep(0.1)

    resp = client.get(f"/api/chat/stream/{tid}?idx=0")
    body = resp.get_data(as_text=True)
    events = [
        json.loads(x.split("data: ", 1)[1]) for x in body.splitlines() if x.startswith("data: ")
    ]
    types = [e["type"] for e in events]
    assert "progress" in types
    assert types[-1] == "done"
    final = [e for e in events if e["type"] == "done"][0]
    assert final["result"]["answer"] == "结论A"
    _join_task(tid)


def test_cancel_flow(client, monkeypatch):
    started = threading.Event()

    def fake_ask(q, a, is_cancelled=None, progress=None, **kw):
        started.set()
        deadline = time.time() + 10
        while time.time() < deadline:
            if is_cancelled and is_cancelled():
                raise chat.ChatCancelled("用户已取消")
            time.sleep(0.1)
        raise chat.ChatCancelled("超时兜底")

    monkeypatch.setattr(chat, "ask_agent", fake_ask)
    tid = _start(client).get_json()["task_id"]
    assert started.wait(10)
    r = client.post(f"/api/chat/cancel/{tid}")
    assert r.status_code == 200
    # 等任务线程标记取消
    deadline = time.time() + 10
    while time.time() < deadline:
        detail = client.get(f"/api/chat/sessions/{tid}").get_json()
        if any("已取消" in m["content"] for m in detail["messages"]):
            break
        time.sleep(0.1)
    resp = client.get(f"/api/chat/stream/{tid}?idx=0")
    body = resp.get_data(as_text=True)
    assert '"type": "cancelled"' in body
    _join_task(tid)


def test_start_rejects_empty_question(client):
    assert client.post("/api/chat/start", json={"question": ""}).status_code == 400


def test_stream_unknown_task(client):
    r = client.get("/api/chat/stream/nonexistent")
    assert r.status_code == 200  # SSE 通道
    assert "任务不存在" in r.get_data(as_text=True)
