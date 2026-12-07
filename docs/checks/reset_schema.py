"""证据脚本：清掉本工单在测试库里建的对象（只在 dazi_test16 上使用）。"""
from __future__ import annotations

import os

from sqlalchemy import create_engine

DROPS = [
    "DROP TABLE IF EXISTS sales_lead_operation_logs CASCADE",
    "DROP TABLE IF EXISTS sales_lead_ownership_logs CASCADE",
    "DROP TABLE IF EXISTS sales_lead_follow_ups CASCADE",
    "DROP TABLE IF EXISTS sales_leads CASCADE",
    "DROP TABLE IF EXISTS alembic_version CASCADE",
]


def main() -> None:
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.begin() as conn:
        for stmt in DROPS:
            conn.exec_driver_sql(stmt)
    print("schema reset on test database")


if __name__ == "__main__":
    main()
