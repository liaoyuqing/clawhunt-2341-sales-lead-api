"""详情：线索字段 + 当前阶段 + 阶段停留时长 + 最近 5 条跟进 + 归属日志。"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .conftest import (
    CONSULTANT_1,
    CONSULTANT_2,
    SUPERVISOR,
    HEADERS,
    add_follow_up,
    add_ownership_log,
    make_lead,
)


def test_detail_fields_and_stage_stay(client, db):
    entered = datetime.now(UTC) - timedelta(days=3, hours=2)
    lead = make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1, stage="intent",
                     uscc="91310000MA1K0001XA", contact_name="林舟", contact_mobile="13800001111",
                     stage_entered_at=entered)
    resp = client.get(f"/api/sales/leads/{lead.id}", headers=HEADERS["consultant_1"]())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data"]["company_name"] == "星海智联科技"
    assert body["data"]["uscc"] == "91310000MA1K0001XA"
    assert body["stage_info"]["stage"] == "intent"
    assert body["stage_info"]["stay_days"] == 3
    assert 74 <= body["stage_info"]["stay_hours"] <= 75
    assert body["recent_follow_ups"] == []
    assert body["ownership_logs"] == []


def test_detail_recent_five_follow_ups_desc(client, db):
    lead = make_lead(db, company_name="云栖数据服务", owner_id=CONSULTANT_1)
    for n in range(1, 8):
        add_follow_up(db, lead, minutes_ago=n * 60, content=f"第 {n} 次跟进")
    body = client.get(f"/api/sales/leads/{lead.id}", headers=HEADERS["consultant_1"]()).json()
    contents = [x["content"] for x in body["recent_follow_ups"]]
    assert contents == ["第 1 次跟进", "第 2 次跟进", "第 3 次跟进", "第 4 次跟进", "第 5 次跟进"]


def test_detail_ownership_logs(client, db):
    lead = make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_2)
    add_ownership_log(db, lead, action="assigned", to_owner_id=CONSULTANT_2, from_owner_id=None, remark="主管分配")
    add_ownership_log(db, lead, action="transferred", from_owner_id=CONSULTANT_1, to_owner_id=CONSULTANT_2)
    body = client.get(f"/api/sales/leads/{lead.id}", headers=HEADERS["supervisor"]()).json()
    actions = [x["action"] for x in body["ownership_logs"]]
    assert set(actions) == {"assigned", "transferred"}
    assert any(x["from_owner_id"] == str(SUPERVISOR) or x["operator_id"] == str(SUPERVISOR) for x in body["ownership_logs"])


def test_detail_forbidden_for_other_consultant_404(client, db):
    lead = make_lead(db, company_name="青禾文化传播", owner_id=CONSULTANT_2)
    assert client.get(f"/api/sales/leads/{lead.id}", headers=HEADERS["consultant_1"]()).status_code == 404
    assert client.get(f"/api/sales/leads/{lead.id}", headers=HEADERS["consultant_2"]()).status_code == 200


def test_detail_unknown_id_404(client, db):
    assert client.get("/api/sales/leads/00000000-0000-4000-8000-000000000000", headers=HEADERS["supervisor"]()).status_code == 404


def test_detail_bad_uuid_422(client, db):
    assert client.get("/api/sales/leads/not-a-uuid", headers=HEADERS["supervisor"]()).status_code == 422
