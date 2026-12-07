"""打印一次真实的 PostgreSQL 版本与本次迁移创建的表（用于证据日志）。连接串只从环境变量读取。"""
from __future__ import annotations

import os

import psycopg


def main() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")) as conn:
        print(conn.execute("select version()").fetchone()[0])
        # 测试库是共享的，只核对本工单创建的表
        tables = [
            r[0]
            for r in conn.execute(
                "select tablename from pg_tables where schemaname='public' and tablename like 'sales%' order by 1"
            )
        ]
        print("tables:", tables)
        print("alembic_version:", conn.execute("select version_num from alembic_version").fetchone()[0])


if __name__ == "__main__":
    main()
