"""证据脚本：对真实 PostgreSQL 16 起一个 HTTP 应用，按 AC 逐条打真实请求，输出 [AC] 行。

用法（连接串只从环境变量读）：
  python docs/checks/live_demo.py      # TEST_DATABASE_URL 必须指向测试库
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("DATABASE_URL", os.environ.get("TEST_DATABASE_URL", ""))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, delete, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.clients.duplicate_detection import ConflictLevel  # noqa: E402
from app.deps import get_detector  # noqa: E402
from app.iam import issue_session_token  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import FollowUp, LeadChangeLog, Lead  # noqa: E402
from tests.conftest import ScriptedDetector, make_lead  # noqa: E402

ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE = uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
SUP = uuid.UUID("33333333-3333-4333-8333-333333333333")
OWNER = uuid.UUID("44444444-4444-4444-8444-444444444444")
C1 = uuid.UUID("55555555-5555-4555-8555-555555555555")
C2 = uuid.UUID("66666666-6666-4666-8666-666666666666")


# 演示用会话密钥：只在本进程内签发令牌，真实环境由 S2-IAM 用 IAM_SESSION_SECRET 签发
DEMO_SECRET = "live-demo-session-secret-local-only"
os.environ["IAM_SESSION_SECRET"] = DEMO_SECRET


def hdr(uid, role):
    claims = {"sub": str(uid), "org": str(ORG), "site": str(SITE), "role": role,
              "scopes": ["self"] if role == "consultant" else ["org"],
              "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp())}
    return {"X-Session": issue_session_token(claims, DEMO_SECRET)}


def line(tag, **kv):
    print(tag, json.dumps(kv, ensure_ascii=False))


def main() -> int:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print("TEST_DATABASE_URL not set")
        return 2
    eng = create_engine(url, future=True)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    with eng.begin() as c:
        for t in ("sales_lead_operation_logs", "sales_lead_ownership_logs", "sales_lead_follow_ups", "sales_leads", "alembic_version"):
            c.exec_driver_sql(f"DROP TABLE IF EXISTS {t} CASCADE")
    command.upgrade(cfg, "head")
    line("[ENV]", database="PostgreSQL 16 test instance", migration="alembic upgrade head -> 0001_sales_leads")

    factory = sessionmaker(bind=eng, expire_on_commit=False, future=True)
    detector = ScriptedDetector()
    app = create_app()
    app.state.session_factory = factory
    app.dependency_overrides[get_detector] = lambda: detector
    client = TestClient(app)

    now = datetime.now(UTC)
    with factory() as db:
        a1 = make_lead(db, company_name="星海智联科技", owner_id=C1, stage="contacted", source_channel="event",
                       intent_space_type="office", contact_name="林舟", contact_mobile="13800001111",
                       registered_at=now - timedelta(days=30), last_follow_up_at=now - timedelta(days=2),
                       stage_entered_at=now - timedelta(days=5))
        make_lead(db, company_name="云栖数据服务", owner_id=C1, stage="intent", source_channel="referral",
                  intent_space_type="meeting_room", contact_name="苏黎", registered_at=now - timedelta(days=20),
                  last_follow_up_at=now - timedelta(days=6), stage_entered_at=now - timedelta(days=6))
        make_lead(db, company_name="北辰供应链", owner_id=C1, stage="contracting", source_channel="phone",
                  intent_space_type="event_hall", contact_name="何沐", registered_at=now - timedelta(days=5),
                  stage_entered_at=now - timedelta(days=1))
        make_lead(db, company_name="青禾文化传播", owner_id=C2, stage="new", source_channel="inbound_form",
                  contact_name="沈岚", registered_at=now - timedelta(days=2), last_follow_up_at=None,
                  stage_entered_at=now - timedelta(days=6))
        make_lead(db, company_name="白鹭医疗器械", owner_id=None, stage="new", source_channel="phone",
                  contact_name="叶青", registered_at=now - timedelta(days=15), stage_entered_at=now - timedelta(days=8))
        for i in range(1, 8):
            db.add(FollowUp(org_id=ORG, site_id=SITE, lead_id=a1.id, followed_by=C1,
                            followed_at=now - timedelta(hours=i), method="call", content=f"第{i}次跟进"))
        db.add(LeadChangeLog(org_id=ORG, site_id=SITE, lead_id=a1.id, action="assigned",
                             to_owner_id=C1, operator_id=SUP, remark="主管分配"))
        db.commit()
        a1_id = str(a1.id)

    def get(params, uid, role):
        qs = "&".join(f"{k}={v}" for k, val in params.items() for v in (val if isinstance(val, tuple) else (val,)))
        r = client.get(f"/api/sales/leads?{qs}", headers=hdr(uid, role))
        return r

    filters = [
        ("stage", {"stage": ("new", "intent")}),
        ("source_channel", {"source_channel": "referral"}),
        ("owner_id", {"owner_id": str(C2)}),
        ("intent_space_type", {"intent_space_type": "meeting_room"}),
        ("registered_at", {"registered_from": (now - timedelta(days=21)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "registered_to": (now - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")}),
        ("last_follow_up_at", {"last_follow_up_from": (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                               "last_follow_up_to": (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")}),
        ("will_recycle_soon", {"will_recycle_soon": "true"}),
        ("keyword", {"keyword": "星海"}),
    ]
    for name, params in filters:
        r = get(params, SUP, "supervisor")
        body = r.json()
        line("[AC1-filter]", param=name, query=params, status=r.status_code,
             total=body.get("total"), companies=[i["company_name"] for i in body.get("items", [])])

    # 伪造身份头：顾问带上 supervisor 角色头依然按顾问处理
    forged = dict(hdr(C1, "consultant"))
    forged.update({"X-Role": "supervisor", "X-Permissions": "org", "X-User-Id": str(SUP)})
    r = client.delete(f"/api/sales/leads/{a1_id}", headers=forged)
    line("[IAM-forged-header]", status=r.status_code, detail=r.json()["detail"])
    forged_bad = {"X-Session": issue_session_token({"sub": str(C1), "org": str(ORG), "role": "supervisor"}, "wrong-secret")}
    r = client.delete(f"/api/sales/leads/{a1_id}", headers=forged_bad)
    line("[IAM-forged-token]", status=r.status_code, detail=r.json()["detail"])

    r = get({"owner_id": str(C2)}, C1, "consultant")
    line("[AC1-filter-owner_id-consultant]", status=r.status_code, detail=r.json()["detail"])
    r = get({}, C1, "consultant")
    r2 = get({}, SUP, "supervisor")
    line("[scope]", consultant_total=r.json()["total"], supervisor_total=r2.json()["total"])

    r = get({"page_size": "100"}, SUP, "supervisor")
    line("[AC4]", query="page_size=100", status=r.status_code)
    r = get({"page_size": "101"}, SUP, "supervisor")
    line("[AC4]", query="page_size=101", status=r.status_code, detail=r.json()["detail"][0]["msg"])

    r = client.get(f"/api/sales/leads/{a1_id}", headers=hdr(SUP, "supervisor"))
    d = r.json()
    line("[detail]", status=r.status_code, stage_info=d["stage_info"]["stay_days"],
         follow_ups=[x["content"] for x in d["recent_follow_ups"]],
         ownership_logs=[x["action"] for x in d["ownership_logs"]],
         days_to_recycle=d["data"]["days_to_recycle"])

    for key in ("registered_at", "stage", "owner_id"):
        r = client.patch(f"/api/sales/leads/{a1_id}", json={key: "2026-01-01T00:00:00Z" if key == "registered_at" else ("signed" if key == "stage" else str(C2))},
                         headers=hdr(C1, "consultant"))
        line("[AC2]", field=key, status=r.status_code, detail=r.json()["detail"][0]["msg"])

    detector.level = ConflictLevel.WEAK
    r = client.patch(f"/api/sales/leads/{a1_id}", json={"contact_mobile": "13900002222"}, headers=hdr(C1, "consultant"))
    line("[patch-weak]", status=r.status_code, field="contact_mobile", duplicate_check=r.json()["duplicate_check"])
    detector.level = ConflictLevel.STRONG
    r = client.patch(f"/api/sales/leads/{a1_id}", json={"company_name": "星海智联科技集团"}, headers=hdr(C1, "consultant"))
    line("[patch-strong]", status=r.status_code, field="company_name", level=r.json()["detail"]["level"])
    detector.level = ConflictLevel.NONE

    r = client.delete(f"/api/sales/leads/{a1_id}", headers=hdr(C1, "consultant"))
    line("[AC3]", role="consultant", status=r.status_code, detail=r.json()["detail"])
    r = client.delete(f"/api/sales/leads/{a1_id}", headers=hdr(SUP, "supervisor"))
    body = r.json()
    with factory() as db:
        row = db.get(Lead, a1.id)
        log = db.execute(text("select action from sales_lead_operation_logs where lead_id=:i"), {"i": str(a1.id)}).fetchall()
    line("[AC3]", role="supervisor", status=r.status_code, deleted_at=str(row.deleted_at),
         row_still_exists=True, operation_logs=[x[0] for x in log])
    r = client.get(f"/api/sales/leads/{a1_id}", headers=hdr(SUP, "supervisor"))
    line("[AC3-after]", detail_status=r.status_code)
    r = client.get("/api/sales/leads", headers=hdr(SUP, "supervisor"))
    line("[AC3-after]", list_total=r.json()["total"])

    with factory() as db:
        for t in (FollowUp, LeadChangeLog, Lead):
            db.execute(delete(t))
        db.execute(text("DELETE FROM sales_lead_operation_logs"))
        db.commit()
    for t in ("sales_lead_operation_logs", "sales_lead_ownership_logs", "sales_lead_follow_ups", "sales_leads", "alembic_version"):
        with eng.begin() as c:
            c.exec_driver_sql(f"DROP TABLE IF EXISTS {t} CASCADE")
    line("[cleanup]", dropped=["sales_leads", "sales_lead_follow_ups", "sales_lead_ownership_logs", "sales_lead_operation_logs", "alembic_version"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())