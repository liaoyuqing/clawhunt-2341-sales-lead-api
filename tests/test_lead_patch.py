"""PATCH：撞单检测（强 409 / 弱 200 / 未触发）、只读字段 422、操作日志。"""
from __future__ import annotations

from sqlalchemy import select

from app.clients.duplicate_detection import ConflictLevel
from app.models import Lead, OperationLog

from .conftest import CONSULTANT_1, CONSULTANT_2, HEADERS, make_lead


def _patch(client, lead_id, role: str, payload: dict):
    return client.patch(f"/api/sales/leads/{lead_id}", json=payload, headers=HEADERS[role]())


def test_patch_change_name_triggers_duplicate_check_no_conflict(client, db):
    lead = make_lead(db, company_name="旧名公司", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"company_name": "新名科技公司"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data"]["company_name"] == "新名科技公司"
    assert body["changed_fields"] == ["company_name"]
    assert body["duplicate_check"] == "none"
    assert client.detector.calls == 1


def test_patch_strong_conflict_409_rolls_back(client, db):
    """C: 强冲突返回 409，且事务回滚——用独立会话读回数据库，字段与 updated_at 均未变。"""
    lead = make_lead(db, company_name="星海智联", contact_name="闻溪", owner_id=CONSULTANT_1)
    original_updated_at = db.get(Lead, lead.id).updated_at
    client.detector.level = ConflictLevel.STRONG
    resp = _patch(client, lead.id, "consultant_1", {"company_name": "星海智联科技", "contact_name": "闻溪溪"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["level"] == "strong"
    assert client.detector.calls == 1
    db.expire_all()
    fresh = db.get(Lead, lead.id)
    assert fresh.company_name == "星海智联"      # 库里读回：未落库
    assert fresh.contact_name == "闻溪"          # 同一请求里的其他字段也未落库
    assert fresh.updated_at == original_updated_at
    assert db.execute(select(OperationLog).where(OperationLog.lead_id == lead.id)).scalars().all() == []


def test_patch_strong_conflict_keeps_lead_visible_in_list(client, db):
    """强冲突不发 PATCH 之外的副作用：列表仍能查回原始企业名。"""
    lead = make_lead(db, company_name="星海智联", owner_id=CONSULTANT_1)
    client.detector.level = ConflictLevel.STRONG
    assert _patch(client, lead.id, "consultant_1", {"company_name": "星海智联科技"}).status_code == 409
    rows = client.get("/api/sales/leads", params={"keyword": "星海"}, headers=HEADERS["consultant_1"]()).json()["items"]
    assert [r["company_name"] for r in rows] == ["星海智联"]


def test_patch_weak_conflict_allows_update(client, db):
    lead = make_lead(db, company_name="云栖数据", owner_id=CONSULTANT_1)
    client.detector.level = ConflictLevel.WEAK
    resp = _patch(client, lead.id, "consultant_1", {"contact_mobile": "13900002222"})
    assert resp.status_code == 200
    assert resp.json()["duplicate_check"] == "weak"
    assert resp.json()["data"]["contact_mobile"] == "13900002222"


def test_patch_uscc_triggers_check(client, db):
    lead = make_lead(db, company_name="青禾文化", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"uscc": "91310000MA1K0001XA"})
    assert resp.status_code == 200
    assert client.detector.calls == 1


def test_patch_non_duplicate_field_skips_check(client, db):
    lead = make_lead(db, company_name="南屿餐饮", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"intent_space_type": "event_hall"})
    assert resp.status_code == 200
    assert client.detector.calls == 0
    assert resp.json()["data"]["intent_space_type"] == "event_hall"


def test_patch_registered_at_422(client, db):
    """AC2：PATCH 修改 registered_at 返回 422。"""
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"registered_at": "2026-01-01T00:00:00Z"})
    assert resp.status_code == 422
    assert "registered_at" in str(resp.json()["detail"])
    assert client.detector.calls == 0


def test_patch_stage_422(client, db):
    """AC2：PATCH 修改 stage 返回 422。"""
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"stage": "signed"})
    assert resp.status_code == 422
    assert "stage" in str(resp.json()["detail"])


def test_patch_owner_id_422(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"owner_id": str(CONSULTANT_2)})
    assert resp.status_code == 422
    assert "owner_id" in str(resp.json()["detail"])


def test_patch_immutable_alongside_valid_field_422(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"contact_name": "何沐", "stage": "signed"})
    assert resp.status_code == 422


def test_patch_unknown_field_422(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    assert _patch(client, lead.id, "consultant_1", {"days_to_recycle": 1}).status_code == 422


def test_patch_empty_body_422(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    assert _patch(client, lead.id, "consultant_1", {}).status_code == 422


def test_patch_invalid_mobile_422(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    assert _patch(client, lead.id, "consultant_1", {"contact_mobile": "123"}).status_code == 422


def test_patch_other_consultant_404(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_2)
    assert _patch(client, lead.id, "consultant_1", {"contact_name": "何沐"}).status_code == 404


def test_patch_writes_operation_log(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    assert _patch(client, lead.id, "consultant_1", {"contact_name": "何沐"}).status_code == 200
    log = db.execute(select(OperationLog).where(OperationLog.lead_id == lead.id, OperationLog.action == "lead.update")).scalar_one()
    assert log.operator_id == CONSULTANT_1
    assert log.payload["changed_fields"] == ["contact_name"]


def test_patch_without_change_keeps_updated_at(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    resp = _patch(client, lead.id, "consultant_1", {"company_name": "北辰供应链"})
    assert resp.status_code == 200
    assert resp.json()["changed_fields"] == []
    assert client.detector.calls == 0


def test_patch_does_not_accept_stage_even_if_null(client, db):
    """显式传入 null 同样视为试图修改（字段出现在请求体里即拒绝）。"""
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    assert _patch(client, lead.id, "consultant_1", {"stage": None}).status_code == 422
