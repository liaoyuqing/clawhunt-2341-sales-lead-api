"""测试夹具：只连 TEST_DATABASE_URL 指向的真实 PostgreSQL 16，绝不回落到 SQLite。"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TEST_URL = os.environ.get("TEST_DATABASE_URL", "").strip()

if not TEST_URL:
    pytest.skip(
        "TEST_DATABASE_URL 未设置：本套件只接受真实 PostgreSQL 16 连接串，不回落 SQLite。"
        "示例：set TEST_DATABASE_URL=postgresql+psycopg://postgres:<password>@<db-host>:<db-port>/dazi_test16",
        allow_module_level=True,
    )
if TEST_URL.startswith("sqlite"):
    pytest.exit("TEST_DATABASE_URL 指向 SQLite：本套件只接受 PostgreSQL 16，请改用真实库", returncode=2)
if "+psycopg" not in TEST_URL:
    pytest.exit("TEST_DATABASE_URL 必须带 +psycopg 驱动（例如 postgresql+psycopg://...）", returncode=2)

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, delete, insert, text  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.clients.duplicate_detection import ConflictLevel, DuplicateCheckResult  # noqa: E402
from app.deps import get_detector  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import Base, FollowUp, Lead, LeadChangeLog  # noqa: E402
from app.iam import b64u  # 与运行期同一套 urlsafe-base64

ORG_A = uuid.UUID("11111111-1111-4111-8111-111111111111")
ORG_B = uuid.UUID("22222222-2222-4222-8222-222222222222")
SITE_A = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
SUPERVISOR = uuid.UUID("33333333-3333-4333-8333-333333333333")
OWNER_ROLE = uuid.UUID("44444444-4444-4444-8444-444444444444")
CONSULTANT_1 = uuid.UUID("55555555-5555-4555-8555-555555555555")
CONSULTANT_2 = uuid.UUID("66666666-6666-4666-8666-666666666666")


@dataclass
class ScriptedDetector:
    """可注入的撞单检测桩：按脚本返回强 / 弱 / 无冲突，并记录调用次数。"""

    level: ConflictLevel = ConflictLevel.NONE
    calls: int = 0

    def check(self, session, *, org_id, exclude_lead_id, probe):  # noqa: ANN001
        self.calls += 1
        if self.level is ConflictLevel.NONE:
            return DuplicateCheckResult(ConflictLevel.NONE)
        return DuplicateCheckResult(self.level, (uuid.UUID("99999999-9999-4999-8999-999999999999"),), "脚本冲突")


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(TEST_URL, future=True, pool_pre_ping=True)
    assert eng.dialect.name == "postgresql", "本套件只接受 PostgreSQL 16"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    os.environ["DATABASE_URL"] = TEST_URL
    with eng.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS sales_lead_operation_logs, sales_lead_ownership_logs, sales_lead_follow_ups, sales_leads, alembic_version CASCADE"))
    command.upgrade(cfg, "head")
    yield eng
    Base.metadata.drop_all(eng)
    with eng.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    eng.dispose()


@pytest.fixture()
def session_factory(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with factory() as s:
        s.execute(text("TRUNCATE sales_lead_operation_logs, sales_lead_ownership_logs, sales_lead_follow_ups, sales_leads CASCADE"))
        s.commit()
    with factory() as s:
        s.execute(delete(FollowUp))
        s.execute(delete(LeadChangeLog))
        s.execute(text("DELETE FROM sales_lead_operation_logs"))
        s.execute(delete(Lead))
        s.commit()
    return factory


@pytest.fixture()
def detector():
    return ScriptedDetector()


@pytest.fixture()
def client(session_factory, detector):
    app = create_app()
    app.state.session_factory = session_factory
    app.dependency_overrides[get_detector] = lambda: detector
    with TestClient(app) as c:
        c.detector = detector  # type: ignore[attr-defined]
        yield c


@pytest.fixture()
def db(session_factory):
    with session_factory() as s:
        yield s


TEST_SESSION_SECRET = "test-secret-32-bytes-xxxxxxxx"
os.environ.setdefault("IAM_SESSION_SECRET", TEST_SESSION_SECRET)


def make_session(
    user_id, role, org_id=ORG_A, site_id=SITE_A, scope=("org", "site", "self"), ttl=3600, secret=None
) -> str:
    """现签一枚 v1.载荷.HMAC-SHA256 令牌；密钥与运行期一致。"""
    payload = b64u(json.dumps({
        "sub": str(user_id),
        "org": str(org_id),
        "site": str(site_id),
        "role": role,
        "scope": list(scope),
        "exp": int(time.time()) + ttl,
    }, separators=(",", ":")).encode())
    key = (secret or os.environ["IAM_SESSION_SECRET"]).encode()
    sig = b64u(hmac.new(key, payload.encode(), hashlib.sha256).digest())
    return "v1.%s.%s" % (payload, sig)


IAM_TEST_SECRET = TEST_SESSION_SECRET


def claims(user_id, role, *, org_id=ORG_A, site_id=SITE_A, scope=("org", "site", "self"), ttl=3600, exp=None) -> dict:
    """载荷字典：与 make_session 同口径，供负向用例自己签名。"""
    return {
        "sub": str(user_id),
        "org": str(org_id),
        "site": str(site_id),
        "role": role,
        "scope": list(scope),
        "exp": int(exp) if exp is not None else int(time.time()) + ttl,
    }


def headers(user_id, role, org_id=ORG_A, site_id=SITE_A) -> dict[str, str]:
    return {"X-Session": make_session(user_id, role, org_id=org_id, site_id=site_id)}


HEADERS = {
    "supervisor": lambda org=ORG_A: headers(SUPERVISOR, "supervisor", org),
    "consultant_1": lambda org=ORG_A: headers(CONSULTANT_1, "consultant", org),
    "consultant_2": lambda org=ORG_A: headers(CONSULTANT_2, "consultant", org),
    "site_owner": lambda org=ORG_A: headers(OWNER_ROLE, "site_owner", org),
}


def make_lead(db: Session, *, company_name: str, owner_id, stage: str = "contacted", **kw) -> Lead:
    now = datetime.now(UTC)
    lead = Lead(
        org_id=kw.pop("org_id", ORG_A),
        site_id=kw.pop("site_id", SITE_A),
        company_name=company_name,
        uscc=kw.pop("uscc", None),
        contact_name=kw.pop("contact_name", None),
        contact_mobile=kw.pop("contact_mobile", None),
        source_channel=kw.pop("source_channel", "event"),
        intent_space_type=kw.pop("intent_space_type", "office"),
        stage=stage,
        owner_id=owner_id,
        registered_at=kw.pop("registered_at", now - timedelta(days=10)),
        last_follow_up_at=kw.pop("last_follow_up_at", now - timedelta(days=3)),
        stage_entered_at=kw.pop("stage_entered_at", now - timedelta(days=1)),
        service_end_date=kw.pop("service_end_date", None),
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return lead


def add_ownership_log(db: Session, lead: Lead, action: str = "assigned", **kw) -> LeadChangeLog:
    log = LeadChangeLog(
        org_id=lead.org_id,
        site_id=lead.site_id,
        lead_id=lead.id,
        action=action,
        from_owner_id=kw.get("from_owner_id"),
        to_owner_id=kw.get("to_owner_id", lead.owner_id),
        operator_id=kw.get("operator_id", SUPERVISOR),
        remark=kw.get("remark"),
    )
    db.add(log)
    db.commit()
    return log


def add_follow_up(db: Session, lead: Lead, *, minutes_ago: int, content: str = "跟进记录") -> FollowUp:
    fu = FollowUp(
        org_id=lead.org_id,
        site_id=lead.site_id,
        lead_id=lead.id,
        followed_by=lead.owner_id,
        followed_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        method="call",
        content=content,
    )
    db.add(fu)
    db.commit()
    return fu


__all__ = [
    "ORG_A", "ORG_B", "SITE_A", "SUPERVISOR", "OWNER_ROLE", "CONSULTANT_1", "CONSULTANT_2",
    "HEADERS", "headers", "make_lead", "add_ownership_log", "add_follow_up", "insert",
]
