"""核对本工单在测试库里没有留下表（只读查询，不建表不删表）。用法：设置 DATABASE_URL 后运行。"""
from __future__ import annotations

import os
import sys

import psycopg
from sqlalchemy.engine import make_url


def main() -> int:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL / TEST_DATABASE_URL not set")
        return 2
    # 连接参数用 make_url 统一解析后交给 psycopg；口令只来自环境变量，不打印也不落盘
    cfg = make_url(url).translate_connect_args(username="user")
    kw = {k: cfg[k] for k in ("host", "port", "user", "dbname") if k in cfg}
    kw["password"] = cfg.get("password")
    with psycopg.connect(**kw) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select tablename from pg_tables where schemaname='public' "
                "and (tablename like 'sales%' or tablename = 'alembic_version') order by tablename"
            )
            left = [row[0] for row in cur.fetchall()]
            cur.execute("select version()")
            version = cur.fetchone()[0].split(" on ")[0]
    print("server_version:", version)
    print("sales_prefix_tables_left:", left)
    # 用例套件收尾会删表，但 alembic_version 是共享库上的公共表，常被其他工单重建；只统计本工单业务表
    business_left = [t for t in left if t != "alembic_version"]
    print("business_tables_left:", business_left)
    return 0 if not business_left else 1


if __name__ == "__main__":
    raise SystemExit(main())
