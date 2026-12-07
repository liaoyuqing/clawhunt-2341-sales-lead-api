"""开发辅助：只删除本工单自己的表（不碰 schema、不碰别人的表）。用法：设置 TEST_DATABASE_URL/DATABASE_URL 后运行。"""
from __future__ import annotations

import os

import psycopg
from sqlalchemy.engine import make_url

TABLES = (
    "sales_lead_operation_logs",
    "sales_lead_ownership_logs",
    "sales_lead_follow_ups",
    "sales_leads",
    "alembic_version",
)


def main() -> int:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL / TEST_DATABASE_URL not set")
        return 2
    cfg = make_url(url).translate_connect_args(username="user")
    kw = {k: cfg[k] for k in ("host", "port", "user", "password") if k in cfg}
    kw["dbname"] = cfg.get("database") or cfg.get("dbname")
    with psycopg.connect(**kw) as conn:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS " + ", ".join(TABLES) + " CASCADE")
            cur.execute("select tablename from pg_tables where schemaname = 'public' and tablename like 'sales%'")
            print("leftover_after_drop:", [r[0] for r in cur.fetchall()])
        conn.commit()
    print("dropped:", list(TABLES))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
