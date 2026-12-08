"""DELETE：顾问 403、主管软删除 + 操作日志、删除后列表与详情不可见。"""
from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.iam import SECRET_ENV as IAM_SESSION_SECRET_ENV
from app.iam import SessionSecretMissing, issue_session_token
from app.main import create_app
from app.models import Lead, LeadChangeLog, OperationLog

from .conftest import CONSULTANT_1, HEADERS, IAM_TEST_SECRET, claims, make_lead


def test_delete_by_consultant_403(client, db):
    """AC3：顾问调用 DELETE 返回 403，响应体不含 deleted_at，库里未删除、也没有 lead.delete 日志。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers=HEADERS["consultant_1"]())
    assert resp.status_code == 403
    assert "deleted_at" not in resp.json()  # 403 只回 detail，不泄露软删除字段
    db.expire_all()
    assert db.get(Lead, lead.id).deleted_at is None
    logs = db.execute(select(OperationLog).where(OperationLog.action == "lead.delete")).scalars().all()
    assert logs == []  # 被拒的调用不留操作日志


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

def test_client_role_header_is_ignored(client, db):
    """A: 客户端自报身份头无效——顾问带上 supervisor 角色头，删线索仍是 403。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    forged = dict(HEADERS["consultant_1"]())
    forged.update({"X-User-Id": "00000000-0000-4000-8000-0000000000aa", "X-Role": "supervisor",
                   "X-Org-Id": "00000000-0000-4000-8000-0000000000bb", "X-Permissions": "lead:delete"})
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers=forged)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == "仅主管与会所负责人可删除线索"
    db.expire_all()
    assert db.get(Lead, lead.id).deleted_at is None


def test_forged_session_rejected(client, db):
    """A: 令牌签名对不上（换密钥签发）一律 401，不进业务逻辑。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    forged = issue_session_token(claims(CONSULTANT_1, "supervisor"), "attacker-guessed-secret")
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers={"X-Session": forged})
    assert resp.status_code == 401
    assert "签名" in resp.json()["detail"]
    db.expire_all()
    assert db.get(Lead, lead.id).deleted_at is None


def test_padded_b64url_signature_is_accepted(client, db):
    """带 '=' 填充的合法签名同样是合法 base64url，不能因此拒掉有效令牌。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    token = HEADERS["supervisor"]()["X-Session"]
    head, payload, sig = token.split(".")
    padded = sig + "=" * (-len(sig) % 4)
    assert padded != sig
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers={"X-Session": f"{head}.{payload}.{padded}"})
    assert resp.status_code == 200, resp.text


def test_expired_session_rejected(client, db):
    """A: 过期令牌 401。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    stale = issue_session_token(claims(CONSULTANT_1, "supervisor", exp=int(datetime.now(UTC).timestamp()) - 60), IAM_TEST_SECRET)
    assert client.delete(f"/api/sales/leads/{lead.id}", headers={"X-Session": stale}).status_code == 401


def test_tampered_payload_rejected(client, db):
    """A: 改载荷（把顾问改成主管）而沿用旧签名 → 401。"""
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1)
    token = HEADERS["consultant_1"]()["X-Session"]
    head, payload, sig = token.split(".")
    escalated = base64.urlsafe_b64encode(json.dumps(claims(CONSULTANT_1, "supervisor")).encode()).rstrip(b"=").decode()
    resp = client.delete(f"/api/sales/leads/{lead.id}", headers={"X-Session": f"{head}.{escalated}.{sig}"})
    assert resp.status_code == 401


def test_app_refuses_to_start_without_secret(monkeypatch):
    """A: 没有 IAM_SESSION_SECRET 时拒绝启动，不提供默认密钥。"""
    monkeypatch.delenv(IAM_SESSION_SECRET_ENV, raising=False)
    with pytest.raises(SessionSecretMissing):
        create_app()
