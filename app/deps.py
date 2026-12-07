"""共享依赖：数据库会话、当前用户与撞单检测器（请求级，可用 dependency_overrides 注入）。"""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session, sessionmaker

from .clients.duplicate_detection import DuplicateDetectorBase, LocalDuplicateDetector
from .db import get_engine
from .iam import Principal, get_current_principal

__all__ = ["Principal", "get_current_principal", "get_db", "get_detector"]


def get_db(request: Request) -> Iterator[Session]:
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:
        factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    session = factory()
    try:
        yield session
    finally:
        session.close()


def get_detector() -> DuplicateDetectorBase:
    """撞单检测器默认走本地实现；接入真实服务时在启动处覆盖本依赖即可。"""
    return LocalDuplicateDetector()
