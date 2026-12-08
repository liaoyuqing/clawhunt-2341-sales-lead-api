"""线索列表 / 详情 / 编辑 / 删除的查询与写入逻辑。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.orm import Session

from ..clients.duplicate_detection import ConflictLevel, DuplicateDetectorBase, DuplicateProbe
from ..domain import RECYCLABLE_STAGES, STAGE_ORDER, Role
from ..iam import Principal
from ..models import FollowUp, Lead, LeadChangeLog, OperationLog
from ..recycle import days_to_recycle
from ..schemas import LeadUpdateRequest, MAX_PAGE_SIZE
from ..settings import SETTINGS


@dataclass(frozen=True)
class ListFilters:
    stages: tuple[str, ...] = ()
    source_channel: str | None = None
    owner_id: uuid.UUID | None = None
    intent_space_type: str | None = None
    registered_from: datetime | None = None
    registered_to: datetime | None = None
    last_follow_up_from: datetime | None = None
    last_follow_up_to: datetime | None = None
    will_recycle_soon: bool = False
    keyword: str | None = None
    sort_by: str = "registered_at"
    order: str = "desc"
    page: int = 1
    page_size: int = 20


def utcnow() -> datetime:
    return datetime.now(UTC)


def lead_base_select(principal: Principal) -> Select:
    """所有线索查询的唯一入口：先按组织 + 软删除过滤，再按 IAM 数据范围过滤。"""
    stmt = select(Lead).where(Lead.org_id == principal.org_id, Lead.deleted_at.is_(None))
    if not principal.is_supervisor_or_above:
        stmt = stmt.where(Lead.owner_id == principal.user_id)
    return stmt


def _like_escape(value: str) -> str:
    """把 LIKE/ILIKE 的通配符转义成字面量（ESCape 字符为反斜杠）。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _apply_filters(stmt: Select, f: ListFilters, now: datetime) -> Select:
    if f.stages:
        stmt = stmt.where(Lead.stage.in_(list(f.stages)))
    if f.source_channel:
        stmt = stmt.where(Lead.source_channel == f.source_channel)
    if f.owner_id is not None:
        stmt = stmt.where(Lead.owner_id == f.owner_id)
    if f.intent_space_type:
        stmt = stmt.where(Lead.intent_space_type == f.intent_space_type)
    if f.registered_from is not None:
        stmt = stmt.where(Lead.registered_at >= f.registered_from)
    if f.registered_to is not None:
        stmt = stmt.where(Lead.registered_at <= f.registered_to)
    if f.last_follow_up_from is not None:
        stmt = stmt.where(Lead.last_follow_up_at >= f.last_follow_up_from)
    if f.last_follow_up_to is not None:
        stmt = stmt.where(Lead.last_follow_up_at <= f.last_follow_up_to)
    if f.will_recycle_soon:
        # 与 days_to_recycle 同一口径（向下取整的完整整天数）：
        # days = floor((stage_entered_at + window - now) / 1 天)，要求 0 <= days <= soon
        # <=> 剩余时长 ∈ [0, (soon+1) 天)
        # <=> 进入阶段时刻 ∈ [now-window, now-window+soon+1)
        # 下界含等比“今天内到期”，上界开区间排除刚好多一天的行，逾期行（剩余为负）自然不命中。
        stmt = stmt.where(
            Lead.stage.in_([s.value for s in RECYCLABLE_STAGES]),
            Lead.owner_id.is_not(None),
            Lead.stage_entered_at >= now - timedelta(days=SETTINGS.recycle_window_days),
            Lead.stage_entered_at
            < now - timedelta(days=SETTINGS.recycle_window_days - SETTINGS.recycle_soon_days - 1),
        )
    if f.keyword and f.keyword.strip():
        # 用户输入里的 % _ \ 必须转义：否则 "%" 会退化成“匹配任意串”，把不该看的行带出来。
        pattern = f"%{_like_escape(f.keyword.strip())}%"
        stmt = stmt.where(
            or_(
                Lead.company_name.ilike(pattern, escape="\\"),
                Lead.contact_name.ilike(pattern, escape="\\"),
            )
        )
    return stmt


def _order_by(stmt: Select, sort_by: str, order: str) -> Select:
    if sort_by == "stage":
        rank = case(STAGE_ORDER, value=Lead.stage, else_=99)
        col = rank.desc() if order == "desc" else rank.asc()
        return stmt.order_by(col, Lead.id)
    column = Lead.registered_at if sort_by == "registered_at" else Lead.last_follow_up_at
    col = column.desc() if order == "desc" else column.asc()
    return stmt.order_by(col.nulls_last(), Lead.id)


def to_item(lead: Lead, now: datetime) -> dict:
    return {
        "id": lead.id,
        "org_id": lead.org_id,
        "site_id": lead.site_id,
        "company_name": lead.company_name,
        "uscc": lead.uscc,
        "contact_name": lead.contact_name,
        "contact_mobile": lead.contact_mobile,
        "source_channel": lead.source_channel,
        "intent_space_type": lead.intent_space_type,
        "stage": lead.stage,
        "owner_id": lead.owner_id,
        "registered_at": lead.registered_at,
        "last_follow_up_at": lead.last_follow_up_at,
        "stage_entered_at": lead.stage_entered_at,
        "days_to_recycle": days_to_recycle(
            stage=lead.stage,
            owner_id=lead.owner_id,
            stage_entered_at=lead.stage_entered_at,
            now=now,
            window_days=SETTINGS.recycle_window_days,
        ),
        "created_at": lead.created_at,
        "updated_at": lead.updated_at,
    }


def list_leads(session: Session, principal: Principal, f: ListFilters) -> dict:
    if f.page_size > MAX_PAGE_SIZE:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="page_size 不超过 100")
    consultant_other = (
        f.owner_id is not None
        and not principal.is_supervisor_or_above
        and f.owner_id != principal.user_id
    )
    if consultant_other and SETTINGS.owner_filter_forbidden_mode == "403":
        # 顾问传别人的 owner_id：默认显式 403（不静默忽略，避免越权探测）
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="owner_id 仅主管及以上可用")
    now = utcnow()
    base = _apply_filters(lead_base_select(principal), f, now)
    if consultant_other:
        # OWNER_FILTER_FORBIDDEN_MODE=empty：改为返回空集（仍保持 200 与完整响应结构）
        base = base.where(Lead.id.is_(None))
    total = session.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    stmt = _order_by(base, f.sort_by, f.order).offset((f.page - 1) * f.page_size).limit(f.page_size)
    leads = list(session.execute(stmt).scalars())
    return {
        "items": [to_item(x, now) for x in leads],
        "page": f.page,
        "page_size": f.page_size,
        "total": total,
        "total_pages": (total + f.page_size - 1) // f.page_size,
        "filters": {
            "stage": list(f.stages) or None,
            "source_channel": f.source_channel,
            "owner_id": str(f.owner_id) if f.owner_id else None,
            "intent_space_type": f.intent_space_type,
            "registered_from": f.registered_from.isoformat() if f.registered_from else None,
            "registered_to": f.registered_to.isoformat() if f.registered_to else None,
            "last_follow_up_from": f.last_follow_up_from.isoformat() if f.last_follow_up_from else None,
            "last_follow_up_to": f.last_follow_up_to.isoformat() if f.last_follow_up_to else None,
            "will_recycle_soon": f.will_recycle_soon,
            "keyword": f.keyword,
        },
        "sorted_by": f.sort_by,
        "order": f.order,
    }


def get_lead(session: Session, principal: Principal, lead_id: uuid.UUID) -> Lead:
    lead = session.execute(lead_base_select(principal).where(Lead.id == lead_id)).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="线索不存在")
    return lead


def build_stage_info(lead: Lead, now: datetime) -> dict:
    seconds = max(int((now - lead.stage_entered_at).total_seconds()), 0)
    return {"stage": lead.stage, "entered_at": lead.stage_entered_at, "stay_days": seconds // 86400, "stay_hours": seconds // 3600}


def lead_detail(session: Session, principal: Principal, lead_id: uuid.UUID) -> dict:
    lead = get_lead(session, principal, lead_id)
    now = utcnow()
    follow_ups = list(
        session.execute(
            select(FollowUp)
            .where(FollowUp.lead_id == lead.id, FollowUp.deleted_at.is_(None))
            .order_by(FollowUp.followed_at.desc(), FollowUp.id)
            .limit(5)
        ).scalars()
    )
    logs = list(
        session.execute(
            select(LeadChangeLog)
            .where(LeadChangeLog.lead_id == lead.id)
            .order_by(LeadChangeLog.created_at.desc(), LeadChangeLog.id)
        ).scalars()
    )
    return {
        "data": to_item(lead, now),
        "stage_info": build_stage_info(lead, now),
        "recent_follow_ups": [
            {"id": x.id, "followed_at": x.followed_at, "method": x.method, "content": x.content, "followed_by": x.followed_by}
            for x in follow_ups
        ],
        "ownership_logs": [
            {
                "id": x.id,
                "action": x.action,
                "from_stage": x.from_stage,
                "to_stage": x.to_stage,
                "from_owner_id": x.from_owner_id,
                "to_owner_id": x.to_owner_id,
                "operator_id": x.operator_id,
                "remark": x.remark,
                "created_at": x.created_at,
            }
            for x in logs
        ],
    }


DUPLICATE_FIELDS: tuple[str, ...] = ("company_name", "uscc", "contact_mobile")


def patch_lead(
    session: Session,
    principal: Principal,
    lead_id: uuid.UUID,
    payload: LeadUpdateRequest,
    detector: DuplicateDetectorBase,
) -> dict:
    lead = get_lead(session, principal, lead_id)
    if not payload.model_fields_set:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="没有可更新的字段")
    changed = [f for f in payload.model_fields_set if getattr(payload, f) != getattr(lead, f)]
    dup_level = "none"
    touched_dup = [f for f in changed if f in DUPLICATE_FIELDS]
    if touched_dup:
        probe = DuplicateProbe(
            uscc=payload.uscc if "uscc" in payload.model_fields_set else None,
            contact_mobile=payload.contact_mobile if "contact_mobile" in payload.model_fields_set else None,
            company_name=payload.company_name if "company_name" in payload.model_fields_set else None,
        )
        result = detector.check(session, org_id=principal.org_id, exclude_lead_id=lead.id, probe=probe)
        if result.level is ConflictLevel.STRONG:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "field": touched_dup[0],
                    "level": "strong",
                    "matched_lead_ids": [str(x) for x in result.matched_lead_ids],
                    "message": "撞单检测命中强冲突，需主管核对后再修改",
                },
            )
        dup_level = result.level.value
    for field in changed:
        setattr(lead, field, getattr(payload, field))
    if changed:
        session.add(
            OperationLog(
                org_id=principal.org_id,
                site_id=principal.site_id,
                lead_id=lead.id,
                action="lead.update",
                operator_id=principal.user_id,
                operator_role=principal.role,
                payload={"changed_fields": changed, "duplicate_check": dup_level},
                created_by=principal.user_id,
            )
        )
        session.commit()
        session.refresh(lead)
    return {
        "data": to_item(lead, utcnow()),
        "changed_fields": changed,
        "duplicate_check": "weak" if dup_level == "weak" else "none",
        "stage_info": build_stage_info(lead, utcnow()),
    }


def delete_lead(session: Session, principal: Principal, lead_id: uuid.UUID) -> dict:
    if principal.role not in (Role.SUPERVISOR.value, Role.SITE_OWNER.value):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅主管与会所负责人可删除线索")
    lead = get_lead(session, principal, lead_id)
    now = utcnow()
    lead.deleted_at = now
    log = OperationLog(
        org_id=principal.org_id,
        site_id=principal.site_id,
        lead_id=lead.id,
        action="lead.delete",
        operator_id=principal.user_id,
        operator_role=principal.role,
        payload={"soft_delete": True, "owner_id": str(lead.owner_id) if lead.owner_id else None},
        created_by=principal.user_id,
    )
    session.add(log)
    session.add(
        LeadChangeLog(
            org_id=principal.org_id,
            site_id=principal.site_id,
            lead_id=lead.id,
            action="deleted",
            from_owner_id=lead.owner_id,
            operator_id=principal.user_id,
            remark="删除操作（软删除）",
            created_by=principal.user_id,
        )
    )
    session.commit()
    session.refresh(log)
    return {"id": lead.id, "deleted": True, "deleted_at": lead.deleted_at, "operation_log_id": log.id}
