"""单元测试: 上下文压缩 (滚动摘要) + 语义检索记忆 — mock LLM/embed, 无网络。"""

import json

import pytest

from dbmeta import chat, chatstore, memory

pytestmark = pytest.mark.unit


# ===== chat.compact (滚动摘要) =====


def test_compact_merges_summary_and_messages(monkeypatch):
    captured = {}

    def fake_llm(system, user, provider="auto", max_tokens=4000, temperature=0.3):
        captured["system"] = system
        captured["user"] = user
        return "合并后的摘要", {"total_tokens": 10}

    monkeypatch.setattr(chat, "llm_call", fake_llm)
    msgs = [
        {"role": "user", "content": "问题1"},
        {"role": "assistant", "content": "答案1"},
    ]
    out = chat.compact("此前摘要X", msgs)
    assert out == "合并后的摘要"
    assert "此前摘要X" in captured["user"]
    assert "问题1" in captured["user"] and "答案1" in captured["user"]
    assert "摘要器" in captured["system"]


def test_compact_llm_failure_falls_back(monkeypatch):
    def fake_llm(**kw):
        raise RuntimeError("llm down")

    monkeypatch.setattr(chat, "llm_call", fake_llm)
    assert chat.compact("旧摘要", [{"role": "user", "content": "q"}]) == "旧摘要"


def test_compact_empty_output_falls_back(monkeypatch):
    monkeypatch.setattr(chat, "llm_call", lambda **kw: ("  ", {"total_tokens": 0}))
    assert chat.compact("旧摘要", [{"role": "user", "content": "q"}]) == "旧摘要"


# ===== chatstore: 摘要列 + 记忆嵌入列 =====


@pytest.fixture()
def store(tmp_path, monkeypatch):
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()
    return chatstore


def test_set_and_get_summary(store):
    sid = store.create_session("t")["id"]
    store.add_message(sid, "user", "q1")
    store.add_message(sid, "assistant", "a1")
    store.set_summary(sid, "滚动摘要", upto_id=1)
    got = store.get_session(sid)
    assert got["summary"] == "滚动摘要"
    assert got["summary_upto"] == 1


def test_memories_with_embedding_roundtrip(store):
    sid = store.create_session("t")["id"]
    store.add_memories(
        sid,
        ["事实A", "事实B"],
        database="mydb",
        source_session=sid,
        embeddings=[[0.1, 0.2], [0.3, 0.4]],
    )
    rows = store.search_memories(terms=["事实"], limit=10)
    assert len(rows) == 2
    emb = [json.loads(r["embedding"]) for r in rows]
    assert [0.1, 0.2] in emb and [0.3, 0.4] in emb


def test_memories_no_embedding_roundtrip(store):
    sid = store.create_session("t")["id"]
    store.add_memories(sid, ["纯关键词事实"], database=None)
    rows = store.search_memories(terms=["关键词"], limit=5)
    assert len(rows) == 1


# ===== memory.remember (提取+向量化+落库) =====


def test_remember_extracts_and_stores(tmp_path, monkeypatch):
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()

    from types import SimpleNamespace

    captured = {}

    class _Msg:
        content = ""

    class _Choice:
        message = _Msg()

    class _Resp:
        choices = [_Choice()]
        usage = SimpleNamespace(prompt_tokens=1, completion_tokens=2, total_tokens=3)

    class _Completions:
        @staticmethod
        def create(**kwargs):
            captured.update(kwargs)
            return _Resp()

    class _Chat:
        completions = _Completions()

    class _Client:
        chat = _Chat()

    monkeypatch.setattr(chat, "llm_call", lambda **kw: ('["事实X"]', {"total_tokens": 1}))
    n = memory.remember("q", "a", conn_id="c1", provider="zhipu")
    assert n == 1
    rows = chatstore.search_memories(terms=["事实"], limit=5)
    assert any("事实X" in r["content"] for r in rows)


def test_remember_extraction_failure_returns_zero(tmp_path, monkeypatch):
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()

    def boom(question, answer, provider="auto"):
        raise RuntimeError("llm down")

    monkeypatch.setattr(chat, "extract_memories", boom)
    assert memory.remember("q", "a", conn_id="c1") == 0


# ===== memory.retrieve_memories (混合检索排序) =====


def test_retrieve_ranks_by_embedding(tmp_path, monkeypatch):
    store = chatstore
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()
    store.add_memories(
        "c1",
        ["行情扫描库", "支付结算库"],
        database=None,
        embeddings=[[1.0, 0.0], [0.0, 1.0]],
    )
    import dbmeta.memory as mem

    monkeypatch.setattr(mem, "embed_texts", lambda texts: [[0.9, 0.1]])
    out = mem.retrieve_memories("行情扫描相关", conn_id="c1", database=None)
    assert out and "行情扫描" in out[0]


def test_retrieve_keyword_only_when_no_embeddings(tmp_path, monkeypatch):
    chatstore.set_resolver(lambda: tmp_path / "chat.db")
    chatstore.init()
    store = chatstore
    store.add_memories("c1", ["库存管理系统, 处理出入库单据"], database=None, embeddings=None)
    monkeypatch.setattr(
        mem := __import__("dbmeta.memory", fromlist=["memory"]), "embed_texts", lambda texts: None
    )
    out = mem.retrieve_memories("库存管理", conn_id="c1", database=None)
    assert out and "库存" in out[0]
