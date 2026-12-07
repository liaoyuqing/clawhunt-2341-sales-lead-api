"""Database engine and session dependency.

All connection settings come from the DATABASE_URL environment variable;
nothing is hard-coded. SQLAlchemy 2 style with the psycopg (v3) driver.
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

ENGINE_OPTIONS: dict[str, Any] = {"pool_pre_ping": True, "future": True}


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url


def build_engine(url: str | None = None) -> Engine:
    return create_engine(url or database_url(), **ENGINE_OPTIONS)


_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = build_engine()
    return _engine


def get_session() -> Iterator[Session]:
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    session = factory()
    try:
        yield session
    finally:
        session.close()
