"""DELETE：顾问 403、主管软删除 + 操作日志、删除后列表与详情不可见。"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from app.models import Lead, LeadChangeLog, OperationLog

from .conftest import CONSULTANT_1, HEADERS, make_lead


def test_delete_by_consultant_403(client, db):
    """AC3：顾问调用 DELETE 返回 403。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers=HEADERS["consultant_1"]())
    assert resp.status_code == 403
    db.expire_all()
    assert db.get(Lead, lead.id).deleted_at is None


def test_delete_by_supervisor_sets_deleted_at(client, db):
    """AC3：主管调用后该记录 deleted_at 不为空。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers=HEADERS["supervisor"]())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deleted"] is True
    db.expire_all()
    row = db.get(Lead, lead.id)
    assert row is not None  # 软删除：物理行仍在
    assert row.deleted_at is not None
    assert row.deleted_at.tzinfo is not None


def test_delete_by_site_owner_allowed(client, db):
    lead = make_lead(db, company_name="云栖数据服务", owner_id=CONSULTANT_1)
    assert client.delete(f"/api/sales/leads/{lead.id}", headers=HEADERS["site_owner"]()).status_code == 200
    db.expire_all()
    assert db.get(Lead, lead.id).deleted_at is not None


def test_delete_writes_operation_log(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1)
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers=HEADERS["supervisor"]())
    log_id = resp.json()["operation_log_id"]
    log = db.get(OperationLog, log_id)
    assert log is not None and log.action == "lead.delete"
    assert log.payload["soft_delete"] is True
    own = db.execute(select(LeadChangeLog).where(LeadChangeLog.lead_id == lead.id, LeadChangeLog.action == "deleted")).scalar_one()
    assert own is not None


def test_deleted_lead_hidden_from_list_and_detail(client, db):
    keep = make_lead(db, company_name="保留公司", owner_id=CONSULTANT_1)
    gone = make_lead(db, company_name="删除公司", owner_id=CONSULTANT_1)
    assert client.delete(f"/api/sales/leads/{gone.id}", headers=HEADERS["supervisor"]()).status_code == 200
    items = client.get("/api/sales/leads", headers=HEADERS["supervisor"]()).json()["items"]
    assert [i["id"] for i in items] == [str(keep.id)]
    assert client.get(f"/api/sales/leads/{gone.id}", headers=HEADERS["supervisor"]()).status_code == 404
    assert client.delete(f"/api/sales/leads/{gone.id}", headers=HEADERS["supervisor"]()).status_code == 404


def test_delete_unknown_404(client, db):
    assert client.delete("/api/sales/leads/00000000-0000-4000-8000-000000000000", headers=HEADERS["supervisor"]()).status_code == 404


def test_delete_without_identity_401(client, db):
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    assert client.delete(f"/api/sales/leads/{lead.id}").status_code == 401


def test_updated_at_refreshed_on_delete(client, db):
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    before = datetime.now(UTC)
    client.delete(f"/api/sales/leads/{lead.id}", headers=HEADERS["supervisor"]())
    db.expire_all()
    row = db.get(Lead, lead.id)
    assert row.updated_at >= row.created_at
    assert row.deleted_at >= before.replace(microsecond=0)
