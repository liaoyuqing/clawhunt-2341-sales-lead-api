"""核对证据：本工单的表是否已全部清理（连接串只从环境变量读取）。"""
from __future__ import annotations

import os

from sqlalchemy import create_engine, text


def main() -> None:
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as conn:
        rows = conn.execute(
            text("select tablename from pg_tables where schemaname='public' and tablename like :p order by 1"),
            {"p": "sales\\_%"},
        ).fetchall()
        ver = conn.execute(text("select to_regclass('public.alembic_version')")).fetchone()[0]
        ver_num = (
            conn.execute(text("select version_num from alembic_version")).scalar() if ver is not None else None
        )
    print("sales_prefix_tables_left:", [r[0] for r in rows])
    print("alembic_version_present:", ver is not None, "version_num:", ver_num)
    print("NOTE: alembic_version 表在共享库中由本次迁移创建/写入，清理脚本会一并删除")


if __name__ == "__main__":
    main()
