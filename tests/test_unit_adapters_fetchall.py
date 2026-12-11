"""单元测试：adapters.base.fetchall 的游标行兼容性

回归背景: MySQLAdapter 用 pymysql DictCursor (行是 dict), 而 fetchall 曾无条件
执行 dict(zip(cols, row)) —— 迭代 dict 得到的是 key, 于是每列都被映射成自己的列名,
/api/databases 返回 {"database": "name", "size_bytes": "size_bytes", ...} 这种垃圾数据。
线上连上真实 MySQL 后才暴露。
"""

import pytest

from dbmeta.adapters.base import BaseAdapter

pytestmark = pytest.mark.unit


class FakeCursor:
    """模拟 DictCursor 行为: fetchall 返回 list[dict]"""

    def __init__(self, rows, description=None):
        self._rows = rows
        self.description = (
            description if description is not None else [(k,) for k in rows[0].keys()]
        )

    def execute(self, sql, args=()):
        return None

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, rows):
        self._rows = rows

    def cursor(self):
        return FakeCursor(self._rows)

    def close(self):
        return None


class DictRowAdapter(BaseAdapter):
    """模拟 MySQLAdapter: 连接返回字典行游标"""

    name = "fake-dict-row"

    def __init__(self, rows):
        self._rows = rows

    def connect(self, database=None):
        return FakeConn(self._rows)

    def quote_ident(self, name):
        return f"`{self.check_ident(name)}`"

    def list_databases_sql(self):
        return ("select 1", ())

    def list_tables_sql(self, database, limit):
        return ("select 1", ())

    def table_info_sql(self, database, table):
        return ("select 1", ())

    def time_columns_sql(self, database, table):
        return ("select 1", ())

    def max_value_sql(self, database, table, column):
        return ("select 1", ())

    def sample_rows_sql(self, table, limit):
        return ("select 1", ())

    def columns_sql(self, database, table):
        return ("select 1", ())

    def indexes_sql(self, database, table):
        return ("select 1", ())

    def stale_tables_sql(self, database):
        return ("select 1", ())

    def health_check(self):
        return {"ok": True}


class TupleRowAdapter(DictRowAdapter):
    """模拟 psycopg2 / pymysql 默认游标: 行是 tuple"""

    name = "fake-tuple-row"

    def connect(self, database=None):
        conn = FakeConn(None)
        conn.cursor = lambda: _TupleCursor(self._rows)
        return conn


class _TupleCursor:
    def __init__(self, rows):
        self._rows = rows
        self.description = [(k,) for k in rows[0].keys()]

    def execute(self, sql, args=()):
        return None

    def fetchall(self):
        return [tuple(r.values()) for r in self._rows]


class TestFetchallRowShapes:
    def test_dict_rows_keep_real_values(self):
        rows = [
            {"name": "appdb", "tables": 12, "size_bytes": 4096, "last_update": None},
            {"name": "shop", "tables": 3, "size_bytes": 1024, "last_update": None},
        ]
        a = DictRowAdapter(rows)
        got = a.fetchall("select 1")
        assert got == rows
        assert [r["name"] for r in got] == ["appdb", "shop"]

    def test_tuple_rows_still_zip_with_description(self):
        rows = [
            {"name": "appdb", "tables": 12, "size_bytes": 4096, "last_update": None},
        ]
        a = TupleRowAdapter(rows)
        assert a.fetchall("select 1") == rows

    def test_empty_result(self):
        a = DictRowAdapter([{"name": "x"}])
        a._rows = []
        a.connect = lambda database=None: _EmptyConn()
        assert a.fetchall("select 1") == []


class _EmptyConn:
    def cursor(self):
        return _EmptyCursor()

    def close(self):
        return None


class _EmptyCursor:
    description = None

    def execute(self, sql, args=()):
        return None

    def fetchall(self):
        return []
