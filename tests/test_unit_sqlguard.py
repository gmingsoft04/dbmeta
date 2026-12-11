"""单元测试: sqlguard 只读 SQL 守卫 — 无网络/无数据库。"""

import pytest

from dbmeta import sqlguard
from dbmeta.sqlguard import SQLRejected, check

pytestmark = pytest.mark.unit


# ===== 放行 =====


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "select * from users",
        "  SELECT name FROM t WHERE id = 1;  ",  # 末尾分号容忍
        "SHOW TABLES",
        "SHOW DATABASES",
        "EXPLAIN SELECT * FROM t",
        "DESC users",
        "DESCRIBE users",
        "WITH t AS (SELECT 1 AS x) SELECT x FROM t",
        "-- 注释\nSELECT 1 -- 行内注释",
        "/* 块注释 */ SELECT 1",
        "SELECT * FROM t /* DROP TABLE x */ WHERE id = 1",  # 注释里的写操作不误伤
        "SELECT last_update FROM t",  # 列名含 update 不误伤
        "SELECT COUNT(*) FROM information_schema.tables",
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'",
    ],
)
def test_allows_readonly(sql):
    out = check(sql)
    assert out.strip()
    assert not out.strip().endswith(";")


# ===== 拒绝 =====


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE users SET name = 'x'",
        "DELETE FROM users",
        "INSERT INTO t VALUES (1)",
        "DROP TABLE users",
        "CREATE TABLE t (id int)",
        "ALTER TABLE t ADD COLUMN c int",
        "TRUNCATE TABLE t",
        "GRANT ALL ON *.* TO 'u'",
        "CALL some_proc()",
        "SET @x = 1",
        "USE mysql",
        "LOCK TABLES t WRITE",
        "VACUUM",
        "",  # 空
        "   ",
        "just some words",  # 非法开头
        "SELECT 1; DROP TABLE users",  # 多语句
        "SELECT * FROM t INTO OUTFILE '/tmp/x'",
        "SELECT * FROM t FOR UPDATE",
        "SELECT * FROM t FOR SHARE",
        "WITH t AS (SELECT 1) DELETE FROM users",  # PG 可写 CTE
        "SELECT pg_sleep(10)",
        "SELECT sleep(10)",
        "SELECT BENCHMARK(1000000, MD5('x'))",
    ],
)
def test_rejects_unsafe(sql):
    with pytest.raises(SQLRejected):
        check(sql)


# ===== LIMIT 自动补全 =====


def test_appends_limit_when_missing():
    out = check("SELECT * FROM big_table")
    assert out.endswith("LIMIT 200")
    assert "LIMIT 10" == check("SELECT * FROM big_table", max_limit=10)[-8:]


def test_keeps_existing_limit():
    out = check("SELECT * FROM t LIMIT 5")
    assert out.count("LIMIT") == 1
    assert out.endswith("LIMIT 5")


def test_no_limit_appended_to_show():
    out = check("SHOW TABLES")
    assert "LIMIT" not in out  # SHOW 不能补 LIMIT (语法不同)


def test_nested_limit_counts_as_protection():
    # 已知限制: 不做顶层语法分析, 子查询里的 LIMIT 也视为已有保护, 不再外层补
    out = check("SELECT * FROM (SELECT * FROM t LIMIT 100000) x")
    assert out.count("LIMIT") == 1


def test_custom_rejection_message():
    with pytest.raises(SQLRejected, match="只允许单条语句"):
        check("SELECT 1; SELECT 2")
