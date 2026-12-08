"""AC1：列表每个筛选条件至少 1 个用例 + 排序 / 分页 / 数据范围 / 回收天数。"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.recycle import days_to_recycle

from .conftest import (
    CONSULTANT_1,
    CONSULTANT_2,
    ORG_B,
    SUPERVISOR,
    HEADERS,
    make_lead,
)

BASE = "/api/sales/leads"


def _get(client, role: str = "supervisor", **params):
    qs = []
    for key, value in params.items():
        if isinstance(value, (list, tuple)):
            qs.extend(f"{key}={v}" for v in value)
        elif value is not None:
            qs.append(f"{key}={value}")
    url = BASE + ("?" + "&".join(qs) if qs else "")
    return client.get(url, headers=HEADERS[role]())


def _keys(body, dataset) -> set[str]:
    ids = {i["id"] for i in body["items"]}
    return {k for k, v in dataset.items() if str(v.id) in ids}


@pytest.fixture()
def dataset(db):
    now = datetime.now(UTC)
    return {
        # 顾问 1 名下 3 条
        "a1": make_lead(db, company_name="星海智联科技", owner_id=CONSULTANT_1, stage="contacted",
                         source_channel="event", intent_space_type="office", uscc="91310000MA1K0001XA",
                         contact_name="林舟", registered_at=now - timedelta(days=30),
                         last_follow_up_at=now - timedelta(days=2), stage_entered_at=now - timedelta(days=1)),
        "a2": make_lead(db, company_name="云栖数据服务", owner_id=CONSULTANT_1, stage="intent",
                         source_channel="referral", intent_space_type="meeting_room",
                         contact_name="苏黎", registered_at=now - timedelta(days=20),
                         last_follow_up_at=now - timedelta(days=6), stage_entered_at=now - timedelta(days=5)),
        "a3": make_lead(db, company_name="北辰供应链", owner_id=CONSULTANT_1, stage="contracting",
                         source_channel="phone", intent_space_type="event_hall", contact_name="何沐",
                         registered_at=now - timedelta(days=5), last_follow_up_at=now - timedelta(days=1),
                         stage_entered_at=now - timedelta(days=4)),
        # 顾问 2 名下 2 条
        "b1": make_lead(db, company_name="青禾文化传播", owner_id=CONSULTANT_2, stage="new",
                         source_channel="inbound_form", intent_space_type="office", contact_name="沈岚",
                         registered_at=now - timedelta(days=2), last_follow_up_at=None,
                         stage_entered_at=now - timedelta(days=6)),
        "b2": make_lead(db, company_name="南屿餐饮管理", owner_id=CONSULTANT_2, stage="visited",
                         source_channel="event", intent_space_type="office", contact_name="程野",
                         registered_at=now - timedelta(days=40), last_follow_up_at=now - timedelta(days=9),
                         stage_entered_at=now - timedelta(days=9, hours=3)),
        # 公海（无归属人）
        "pool": make_lead(db, company_name="白鹭医疗器械", owner_id=None, stage="new", source_channel="phone",
                           contact_name="叶青", registered_at=now - timedelta(days=15),
                           last_follow_up_at=None, stage_entered_at=now - timedelta(days=8)),
        # 另一个组织的线索，任何查询都不应出现
        "other_org": make_lead(db, company_name="远山物流集团", owner_id=SUPERVISOR, org_id=ORG_B, stage="contacted"),
    }


# ---------------- 筛选：stage（多选） ----------------
@pytest.mark.parametrize(
    ("stages", "expected"),
    [
        (("new",), {"b1", "pool"}),
        (("new", "intent"), {"b1", "a2", "pool"}),
        (("contracting", "visited"), {"a3", "b2"}),
    ],
)
def test_filter_stage_multi_select(client, dataset, stages, expected):
    resp = _get(client, stage=list(stages), page_size=100)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert _keys(body, dataset) == expected
    assert body["total"] == len(expected)


def test_filter_stage_invalid_value_422(client, dataset):
    assert _get(client, stage="not_a_stage").status_code == 422


# ---------------- 筛选：source_channel ----------------
@pytest.mark.parametrize(("channel", "expected"), [("event", {"a1", "b2"}), ("inbound_form", {"b1"})])
def test_filter_source_channel(client, dataset, channel, expected):
    resp = _get(client, source_channel=channel)
    assert resp.status_code == 200
    assert _keys(resp.json(), dataset) == expected


# ---------------- 筛选：owner_id（主管可用 / 顾问受限） ----------------
def test_filter_owner_id_supervisor(client, dataset):
    resp = _get(client, "supervisor", owner_id=CONSULTANT_2)
    assert resp.status_code == 200
    assert _keys(resp.json(), dataset) == {"b1", "b2"}


def test_filter_owner_id_consultant_forbidden(client, dataset):
    resp = _get(client, "consultant_1", owner_id=CONSULTANT_2)
    assert resp.status_code == 403
    assert "owner_id" in resp.json()["detail"]


def test_filter_owner_id_consultant_other_empty_when_mode_empty(client, dataset, monkeypatch):
    """OWNER_FILTER_FORBIDDEN_MODE=empty 时改为 200 + 空集（工单「仅主管及以上可用」的另一种合规读法）。"""
    from dataclasses import replace
    import app.services.leads as leads_mod
    monkeypatch.setattr(leads_mod, "SETTINGS", replace(leads_mod.SETTINGS, owner_filter_forbidden_mode="empty"))
    resp = _get(client, "consultant_1", owner_id=CONSULTANT_2)
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == [] and body["total"] == 0 and body["total_pages"] == 0
    # 自筛不受影响，仍能看到自己的数据
    ok = _get(client, "consultant_1", owner_id=CONSULTANT_1)
    assert ok.status_code == 200 and ok.json()["total"] == 3


def test_filter_owner_id_consultant_self_allowed(client, dataset):
    resp = _get(client, "consultant_1", owner_id=CONSULTANT_1)
    assert resp.status_code == 200
    assert resp.json()["total"] == 3


def test_owner_id_filter_role_gate_is_separate_from_data_scope(client, dataset):
    """owner_id 的角色门槛与数据范围过滤是互相独立的两层。

    第一层（角色门槛，工单口径）：能不能「按负责人筛选」。
    第二层（数据范围）：能看到谁的数据。
    顾问按别人筛选时，第一层直接 403，请求不会走到第二层，
    所以响应是 403 错误而不是 200 + 空结果集——这正是两层分工的证据。
    """
    # 主管可用：数据范围是全量，按负责人筛选后命中该负责人名下全部线索
    supervisor_view = _get(client, "supervisor", owner_id=CONSULTANT_2)
    assert supervisor_view.status_code == 200
    assert _keys(supervisor_view.json(), dataset) == {"b1", "b2"}

    # 顾问按自己筛选：放行，且结果与「不带 owner_id 时的数据范围结果」逐条相同
    own_view = _get(client, "consultant_1", owner_id=CONSULTANT_1)
    scope_only = _get(client, "consultant_1")
    assert own_view.status_code == 200
    assert own_view.json()["total"] == 3
    assert [i["id"] for i in own_view.json()["items"]] == [i["id"] for i in scope_only.json()["items"]]

    # 顾问按别人筛选：角色门槛拦下（403），不是数据范围收敛出来的空集（200 + total=0）
    denied = _get(client, "consultant_1", owner_id=CONSULTANT_2)
    assert denied.status_code == 403
    assert "owner_id" in denied.json()["detail"]


# ---------------- 筛选：intent_space_type ----------------
def test_filter_intent_space_type(client, dataset):
    resp = _get(client, intent_space_type="meeting_room")
    assert resp.status_code == 200
    assert [i["company_name"] for i in resp.json()["items"]] == ["云栖数据服务"]


# ---------------- 筛选：registered_at 区间 ----------------
def test_filter_registered_at_range(client, dataset):
    now = datetime.now(UTC)
    start = (now - timedelta(days=21)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    resp = _get(client, registered_from=start, registered_to=end)
    assert resp.status_code == 200
    assert _keys(resp.json(), dataset) == {"a2", "a3", "pool"}


def test_filter_registered_from_only(client, dataset):
    now = datetime.now(UTC)
    resp = _get(client, registered_from=(now - timedelta(days=6)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert _keys(resp.json(), dataset) == {"a3", "b1"}


# ---------------- 筛选：last_follow_up_at 区间 ----------------
def test_filter_last_follow_up_range(client, dataset):
    now = datetime.now(UTC)
    start = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    resp = _get(client, last_follow_up_from=start, last_follow_up_to=end)
    assert resp.status_code == 200
    assert _keys(resp.json(), dataset) == {"a1", "a2", "a3"}


# ---------------- 筛选：will_recycle_soon ----------------
def test_filter_will_recycle_soon(client, db, dataset):
    now = datetime.now(UTC)
    make_lead(db, company_name="边界三天公司", owner_id=CONSULTANT_1, stage="contacted",
              stage_entered_at=now - timedelta(days=3))
    resp = _get(client, will_recycle_soon="true")
    assert resp.status_code == 200
    body = resp.json()
    names = [i["company_name"] for i in body["items"]]
    # 窗口 7 天、剩余天数按完整整天数（向下取整），0 <= days <= 2 => 停留 [4, 7) 天；
    # b1 停留 6 天（剩 1 天）、a2 停留 5 天（剩 2 天）命中，停留 3 天（剩 4 天）与 b2 逾期 9 天（-2）不命中
    assert set(names) == {"青禾文化传播", "云栖数据服务"}
    assert all(0 <= i["days_to_recycle"] <= 2 for i in body["items"])
    assert all(i["owner_id"] is not None for i in body["items"])


def test_filter_will_recycle_soon_excludes_overdue(client, db, dataset):
    now = datetime.now(UTC)
    overdue = make_lead(db, company_name="逾期未回收公司", owner_id=CONSULTANT_1, stage="contacted",
                        stage_entered_at=now - timedelta(days=8.5))
    # 逾期未回收：详情仍返回负的剩余天数，但不属于「未来 2 天内到期」
    detail = client.get(f"{BASE}/{overdue.id}", headers=HEADERS["supervisor"]())
    assert detail.status_code == 200
    assert detail.json()["data"]["days_to_recycle"] == -2
    names = [i["company_name"] for i in _get(client, will_recycle_soon="true").json()["items"]]
    assert "逾期未回收公司" not in names
    # 恰好今天到期（剩 0 天）仍命中
    today = make_lead(db, company_name="今天到期公司", owner_id=CONSULTANT_1, stage="contacted",
                      stage_entered_at=now - timedelta(days=6.5))
    names = [i["company_name"] for i in _get(client, will_recycle_soon="true").json()["items"]]
    assert "今天到期公司" in names
    assert client.get(f"{BASE}/{today.id}", headers=HEADERS["supervisor"]()).json()["data"]["days_to_recycle"] == 0


def test_filter_will_recycle_soon_false_by_default(client, dataset):
    assert _get(client).json()["total"] == 6


# ---------------- 筛选：keyword ----------------
@pytest.mark.parametrize(
    ("kw", "expected"),
    [("星海", {"a1"}), ("苏黎", {"a2"}), ("管理", {"b2"})],
)
def test_filter_keyword(client, dataset, kw, expected):
    resp = _get(client, keyword=kw)
    assert resp.status_code == 200
    assert _keys(resp.json(), dataset) == expected


@pytest.mark.parametrize("kw", ["%", "_", "%星海%", "\\"])
def test_keyword_wildcards_are_literal(client, dataset, kw):
    """% 和 _ 是 LIKE 通配符，用户输入必须当字面量处理，不能把全表带出来。"""
    resp = _get(client, keyword=kw)
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


def test_filter_combined(client, dataset):
    resp = _get(client, stage=["new", "contacted", "visited"], source_channel="event")
    assert _keys(resp.json(), dataset) == {"a1", "b2"}


# ---------------- 排序 ----------------
@pytest.mark.parametrize(
    ("sort_by", "order", "expected"),
    [
        ("registered_at", "asc", ["b2", "a1", "a2", "pool", "a3", "b1"]),
        ("registered_at", "desc", ["b1", "a3", "pool", "a2", "a1", "b2"]),
    ],
)
def test_sort_registered_at_both_orders(client, dataset, sort_by, order, expected):
    resp = _get(client, sort_by=sort_by, order=order)
    assert resp.status_code == 200
    body = resp.json()
    assert body["sorted_by"] == sort_by and body["order"] == order
    by_id = {str(v.id): k for k, v in dataset.items()}
    assert [by_id[i["id"]] for i in body["items"]] == expected


@pytest.mark.parametrize("order", ["asc", "desc"])
def test_sort_stage_both_orders(client, dataset, order):
    resp = _get(client, sort_by="stage", order=order, page_size=100)
    assert resp.status_code == 200
    stages = [i["stage"] for i in resp.json()["items"]]
    rank = {s: i for i, s in enumerate("new contacted visited intent contracting signed lost closed_won closed_lost pool".split())}
    ranks = [rank[s] for s in stages]
    assert ranks == sorted(ranks, reverse=(order == "desc"))
    assert resp.json()["items"][0]["stage"] == ("new" if order == "asc" else "contracting")


def test_sort_last_follow_up_asc_nulls_last(client, dataset):
    resp = _get(client, sort_by="last_follow_up_at", order="asc", page_size=100)
    items = resp.json()["items"]
    followed = [i["last_follow_up_at"] for i in items if i["last_follow_up_at"]]
    assert followed == sorted(followed)
    assert items[-1]["last_follow_up_at"] is None


def test_sort_last_follow_up_desc(client, dataset):
    resp = _get(client, sort_by="last_follow_up_at", order="desc", page_size=100)
    followed = [i["last_follow_up_at"] for i in resp.json()["items"] if i["last_follow_up_at"]]
    assert followed == sorted(followed, reverse=True)
    assert resp.json()["items"][0]["company_name"] == "北辰供应链"


def test_sort_invalid_field_422(client, dataset):
    assert _get(client, sort_by="company_name").status_code == 422


# ---------------- 分页 ----------------
def test_pagination_slices(client, dataset):
    p1 = _get(client, page=1, page_size=4, sort_by="registered_at", order="asc").json()
    p2 = _get(client, page=2, page_size=4, sort_by="registered_at", order="asc").json()
    assert p1["total"] == 6 and p1["total_pages"] == 2
    assert len(p1["items"]) == 4 and len(p2["items"]) == 2
    assert not {i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]}


def test_page_size_max_100_ok(client, dataset):
    resp = _get(client, page_size=100)
    assert resp.status_code == 200
    assert resp.json()["page_size"] == 100


def test_page_size_101_422(client, dataset):
    """AC4：page_size=101 返回 422。"""
    resp = _get(client, page_size=101)
    assert resp.status_code == 422
    assert resp.json()["detail"][0]["loc"][-1] == "page_size"


def test_page_zero_422(client, dataset):
    assert _get(client, page=0).status_code == 422


# ---------------- 数据范围（IAM 桩） ----------------
def test_scope_consultant_sees_only_own(client, dataset):
    resp = _get(client, "consultant_1")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert items and all(i["owner_id"] == str(CONSULTANT_1) for i in items)
    assert resp.json()["total"] == 3


def test_scope_role_switch_changes_result_set(client, dataset):
    """换一个角色，结果集就变：顾问看到自己的 3 条，主管看到全组织 6 条。"""
    consultant = _get(client, "consultant_1").json()
    supervisor = _get(client, "supervisor").json()
    assert consultant["total"] == 3
    assert supervisor["total"] == 6
    assert {i["id"] for i in consultant["items"]} < {i["id"] for i in supervisor["items"]}


def test_scope_org_isolation(client, dataset):
    assert _get(client, "supervisor", keyword="远山").json()["total"] == 0


def test_missing_identity_401(client, dataset):
    assert client.get(BASE).status_code == 401


# ---------------- days_to_recycle 边界 ----------------
@pytest.mark.parametrize(
    ("case_id", "stage", "age_days", "expected"),
    [
        ("remaining-2-days", "contacted", 4.5, 2),   # 剩 2 天 12 小时 -> 2
        ("remaining-3-days", "contacted", 3.5, 3),   # 剩 3 天 12 小时 -> 3
        ("remaining-6-days", "contacted", 0.5, 6),   # 剩 6 天 12 小时 -> 6
        ("under-1-day-floor-to-0", "contacted", 6.5, 0),  # 剩 12 小时按完整整天数算 0
        ("contracting-null", "contracting", 2.0, None),  # 签约中：不参与回收
        ("closed-won-null", "closed_won", 2.0, None),
        ("closed-lost-null", "closed_lost", 2.0, None),
        ("pool-null", "pool", 2.0, None),  # 公海：无归属人，不参与回收
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_days_to_recycle_boundaries(case_id, client, db, stage, age_days, expected):
    now = datetime.now(UTC)
    lead = make_lead(db, company_name=f"回收边界-{stage}-{age_days}", owner_id=None if stage == "pool" else CONSULTANT_1,
                     stage=stage, stage_entered_at=now - timedelta(days=age_days))
    resp = client.get(f"{BASE}/{lead.id}", headers=HEADERS["supervisor"]())
    assert resp.status_code == 200
    assert resp.json()["data"]["days_to_recycle"] == expected


def test_days_to_recycle_contracting_and_pool_in_list(client, db):
    now = datetime.now(UTC)
    make_lead(db, company_name="签约中公司", owner_id=CONSULTANT_1, stage="contracting", stage_entered_at=now - timedelta(days=6))
    make_lead(db, company_name="公海公司", owner_id=None, stage="new", stage_entered_at=now - timedelta(days=6))
    make_lead(db, company_name="普通公司", owner_id=CONSULTANT_1, stage="contacted", stage_entered_at=now - timedelta(days=5.5))
    rows = {i["company_name"]: i["days_to_recycle"] for i in _get(client).json()["items"]}
    assert rows["签约中公司"] is None
    assert rows["公海公司"] is None
    assert rows["普通公司"] == 1


def test_recycle_pure_function_edges():
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    kw = dict(stage="intent", owner_id=CONSULTANT_1, now=now, window_days=7)
    assert days_to_recycle(stage_entered_at=now - timedelta(days=5), **kw) == 2
    assert days_to_recycle(stage_entered_at=now - timedelta(days=6), **kw) == 1
    assert days_to_recycle(stage_entered_at=now - timedelta(days=7), **kw) == 0
    assert days_to_recycle(stage_entered_at=now - timedelta(days=9), **kw) == -2