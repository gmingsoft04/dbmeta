"""单元测试: 问库会话持久化 (SQLite) — 临时目录, 无网络。"""

import pytest

from dbmeta import chatstore

pytestmark = pytest.mark.unit


@pytest.fixture()
def store(tmp_path):
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()
    return chatstore


def test_session_message_roundtrip(store):
    s = store.create_session("哪个库最大?", conn_id="c1", conn_name="生产MySQL", database="mydb")
    sid = s["id"]
    store.add_message(sid, "user", "哪个库最大?")
    traj = [
        {"iter": 1, "role": "assistant", "content": "", "tool_calls": [{"name": "run_sql"}]},
        {"iter": 1, "role": "tool", "name": "run_sql", "result_preview": '{"n": 1}'},
    ]
    store.add_message(
        sid, "assistant", "是 db1, 25.9 GB", sql="SELECT ...", row_count=3, trajectory=traj
    )

    got = store.get_session(sid)
    assert got["title"] == "哪个库最大?"
    assert got["conn_name"] == "生产MySQL"
    assert [m["role"] for m in got["messages"]] == ["user", "assistant"]
    assert got["messages"][1]["sql"] == "SELECT ..."
    assert got["messages"][1]["row_count"] == 3
    # trajectory JSON 往返
    assert got["messages"][1]["trajectory"] == traj


def test_message_without_trajectory_ok(store):
    s = store.create_session("t")
    store.add_message(s["id"], "user", "q")
    m = store.get_session(s["id"])["messages"][0]
    assert m["trajectory"] is None


def test_list_sessions_orders_by_recent(store):
    s1 = store.create_session("first")
    s2 = store.create_session("second")
    store.add_message(s1["id"], "user", "让 first 变成最近更新")
    ids = [x["id"] for x in store.list_sessions()]
    assert ids[0] == s1["id"] and s2["id"] in ids


def test_delete_session_removes_messages(store):
    s = store.create_session("temp")
    store.add_message(s["id"], "user", "q")
    assert store.delete_session(s["id"]) is True
    assert store.get_session(s["id"]) is None
    assert store.delete_session(s["id"]) is False


def test_get_missing_session_returns_none(store):
    assert store.get_session("nope") is None


def test_title_truncated_to_60(store):
    s = store.create_session("x" * 200)
    assert len(s["title"]) == 60
