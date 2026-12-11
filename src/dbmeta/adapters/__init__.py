"""
dbmeta.adapters — DB 适配层
- BaseAdapter: 抽象接口
- MySQLAdapter: pymysql + information_schema
- PostgresAdapter: psycopg2 + pg_catalog/pg_stat

通过 get_adapter() 工厂按 DB_TYPE 环境变量返回对应实例。
"""

from dbmeta.adapters.base import BaseAdapter, get_adapter
from dbmeta.adapters.mysql import MySQLAdapter
from dbmeta.adapters.postgres import PostgresAdapter

__all__ = ["BaseAdapter", "MySQLAdapter", "PostgresAdapter", "get_adapter"]
