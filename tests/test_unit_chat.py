"""单元测试: 问库对话 (chat.ask) — monkeypatch LLM 与假 adapter, 无网络/无真实数据库。"""

import pytest

from dbmeta import chat

pytestmark = pytest.mark.unit


class FakeAdapter:
    name = "mysql"

    def __init__(self, rows=None, fail_times=0, err="no such column: bad_col"):
        self.rows = rows if rows is not None else [{"n": 3}]
        self.fail_times = fail_times
        self.err = err
        self.executed = []

    def fetchall(self, sql, args=(), database=None):
        self.executed.append(sql)
        # 第 fail_times 条之前的查询都失败 (用于模拟 SQL 错误重试)
        if len(self.executed) <= self.fail_times and self.fail_times > 0:
            raise RuntimeError(self.err)
        return self.rows


def _patch_llm(monkeypatch, gen_outputs, answer="这是回答"):
    """按顺序返回预设的 LLM 生成输出。"""
    calls = []

    def fake_llm_call(system, user, provider="auto", max_tokens=4000, temperature=0.3):
        calls.append({"system": system, "user": user})
        if "只读数据库分析助手" in system:
            return gen_outputs.pop(0), {}
        return answer, {}

    monkeypatch.setattr(chat, "llm_call", fake_llm_call)
    return calls


# ===== 正常流程 =====


def test_ask_happy_path(monkeypatch):
    calls = _patch_llm(monkeypatch, ["SELECT COUNT(*) AS n FROM users"])
    a = FakeAdapter(rows=[{"n": 42}])
    r = chat.ask("用户表有多少行?", a, database="mydb")
    assert r["ok"] is True
    assert r["answer"] == "这是回答"
    assert r["row_count_total"] == 1
    assert r["columns"] == ["n"]
    assert r["sql"].endswith("LIMIT 200")  # 自动补 LIMIT
    assert a.executed[0] == r["sql"]
    # 第 2 次 LLM 调用 (回答) 的输入里带 SQL 与结果
    assert "SELECT COUNT(*)" in calls[1]["user"]


def test_ask_uses_fenced_sql(monkeypatch):
    _patch_llm(monkeypatch, ["```sql\nSELECT 1 AS x\n```"])
    r = chat.ask("test", FakeAdapter())
    assert r["sql"].startswith("SELECT 1")


def test_ask_passes_database_to_fetchall(monkeypatch):
    _patch_llm(monkeypatch, ["SHOW TABLES"])
    a = FakeAdapter(rows=[{"Tables_in_db": "users"}])
    chat.ask("有哪些表?", a, database="mydb")
    assert a.executed == ["SHOW TABLES"]  # SHOW 不补 LIMIT


# ===== 失败重试 =====


def test_ask_retries_on_sql_error(monkeypatch):
    calls = _patch_llm(
        monkeypatch,
        [
            "SELECT bad_col FROM users",  # 第 1 次: 列不存在
            "SELECT COUNT(*) AS n FROM users",  # 第 2 次: 修正
        ],
    )
    a = FakeAdapter(rows=[{"n": 7}], fail_times=1, err="Unknown column 'bad_col'")
    r = chat.ask("用户表行数?", a)
    assert r["ok"] is True
    assert len(r["attempts"]) == 1
    assert "Unknown column" in r["attempts"][0]["error"]
    assert len(a.executed) == 2
    # 重试的 prompt 里带了上一次错误
    assert "Unknown column" in calls[1]["user"]


def test_ask_gives_up_after_max_attempts(monkeypatch):
    _patch_llm(monkeypatch, ["SELECT bad1 FROM t", "SELECT bad2 FROM t"])
    a = FakeAdapter(rows=[], fail_times=99, err="always broken")
    r = chat.ask("test", a)
    assert r["ok"] is False
    assert "always broken" in r["answer"]
    assert len(r["attempts"]) == chat._MAX_ATTEMPTS


# ===== 守卫终止 (不重试) =====


def test_ask_guard_rejection_terminates(monkeypatch):
    _patch_llm(monkeypatch, ["DROP TABLE users"])
    a = FakeAdapter()
    with pytest.raises(Exception) as ei:
        chat.ask("删表", a)
    assert "只允许只读查询" in str(ei.value)
    assert a.executed == []  # 根本没执行


# ===== 上下文与历史 =====


def test_ask_builds_metadata_context(monkeypatch):
    calls = _patch_llm(monkeypatch, ["SHOW TABLES"])

    class MetaAdapter(FakeAdapter):
        def list_databases_sql(self):
            return ("SELECT name FROM (SELECT 'db1' AS name UNION ALL SELECT 'db2') t", ())

        def fetchall(self, sql, args=(), database=None):
            # list_databases 与业务查询都返回这批行 (需含 list_databases 依赖的字段)
            return [
                {"name": "db1", "tables": 1, "size_bytes": 10, "last_update": None},
                {"name": "db2", "tables": 2, "size_bytes": 20, "last_update": None},
            ]

    chat.ask("库里有啥?", MetaAdapter(), database=None)
    # 生成 SQL 的 system 里带了元数据上下文
    assert "db1" in calls[0]["system"] and "db2" in calls[0]["system"]


def test_ask_includes_history(monkeypatch):
    calls = _patch_llm(monkeypatch, ["SELECT 1"])
    chat.ask("再细说", FakeAdapter(), history=[{"q": "上一问", "a": "上一答"}])
    assert "上一问" in calls[0]["user"] and "上一答" in calls[0]["user"]


# ===== 结果截断 =====


def test_rows_truncated_in_answer_prompt(monkeypatch):
    calls = _patch_llm(monkeypatch, ["SELECT x FROM t"])
    big = [{"x": "v" * 500, "i": i} for i in range(500)]
    r = chat.ask("test", FakeAdapter(rows=big))
    assert r["row_count_total"] == 500
    assert len(r["rows"]) == chat._MAX_ROWS  # 返回给前端的也截断
    answer_prompt = calls[1]["user"]
    assert len(answer_prompt) < 30_000  # 不会把 500 行全塞进去
