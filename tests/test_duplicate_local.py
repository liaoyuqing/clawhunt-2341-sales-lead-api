"""默认撞单检测实现（LocalDuplicateDetector）的强 / 弱冲突判定，以及依赖可整体注入。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.clients.duplicate_detection import ConflictLevel, DuplicateProbe, LocalDuplicateDetector
from app.deps import get_detector
from app.main import create_app

from .conftest import CONSULTANT_1, HEADERS, ORG_A, make_lead


def test_local_detector_strong_when_two_fields_match(db):
    make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1, uscc="91310000MA1K0001XA", contact_mobile="13800001111")
    probe = DuplicateProbe(company_name="星海智联科技", uscc="91310000MA1K0001XA")
    result = LocalDuplicateDetector().check(db, org_id=ORG_A, exclude_lead_id=None, probe=probe)
    assert result.level is ConflictLevel.STRONG
    assert len(result.matched_lead_ids) == 1


def test_local_detector_weak_when_one_field_matches(db):
    make_lead(db, company_name="云栖数据服务", owner_id=CONSULTANT_1)
    result = LocalDuplicateDetector().check(db, org_id=ORG_A, exclude_lead_id=None, probe=DuplicateProbe(company_name="云栖数据服务"))
    assert result.level is ConflictLevel.WEAK


def test_local_detector_none_and_excludes_self(db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1, uscc="91310000MA1K0002XA")
    det = LocalDuplicateDetector()
    assert det.check(db, org_id=ORG_A, exclude_lead_id=None, probe=DuplicateProbe(company_name="陌生公司")).level is ConflictLevel.NONE
    assert det.check(db, org_id=ORG_A, exclude_lead_id=lead.id, probe=DuplicateProbe(company_name="北辰供应链")).level is ConflictLevel.NONE


def test_detector_dependency_can_be_overridden(session_factory, detector):
    app = create_app()
    app.state.session_factory = session_factory
    app.dependency_overrides[get_detector] = lambda: detector
    assert app.dependency_overrides[get_detector]() is detector


def test_default_detector_used_when_not_overridden(session_factory, db):
    lead = make_lead(db, company_name="星海智联", owner_id=CONSULTANT_1, uscc="91310000MA1K0001XA")
    make_lead(db, company_name="异名公司", owner_id=CONSULTANT_1, uscc="91310000MA1K0001XA", contact_mobile="13800001111")
    app = create_app()
    app.state.session_factory = session_factory
    client = TestClient(app)
    resp = client.patch(
        f"/api/sales/leads/{lead.id}",
        json={"uscc": "91310000MA1K0001XA", "contact_mobile": "13800001111"},
        headers=HEADERS["consultant_1"](),
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["level"] == "strong"
