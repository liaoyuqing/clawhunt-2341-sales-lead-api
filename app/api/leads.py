from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Security
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from ..clients.duplicate_detection import DuplicateDetectorBase
from ..deps import get_db, get_detector
from ..domain import IntentSpaceType, LeadSourceChannel, LeadStage
from ..iam import SESSION_HEADER, Principal, get_current_principal
from ..schemas import (
    DeleteLeadResponse,
    LeadDetailResponse,
    LeadListResponse,
    LeadUpdateRequest,
    LeadUpdateResponse,
    MAX_PAGE_SIZE,
)
from ..services import leads as svc
from ..settings import SETTINGS

# 只为在 OpenAPI 里声明鉴权方式；真正的校验在 get_current_principal 里做
session_token_header = APIKeyHeader(name=SESSION_HEADER, scheme_name="SessionToken", auto_error=False)

router = APIRouter(
    prefix="/api/sales/leads",
    tags=["sales-leads"],
    dependencies=[Security(session_token_header)],
)

IsoDate = Annotated[datetime, Query(description="ISO 8601 时间，含时区")]


@router.get(
    "",
    response_model=LeadListResponse,
    summary="线索列表（筛选 / 排序 / 分页）",
    responses={403: {"description": "顾问传了别人的 owner_id"}, 422: {"description": "参数校验失败（含 page_size 超过 100）"}},
)
def list_leads(
    principal: Annotated[Principal, Depends(get_current_principal)],
    db: Annotated[Session, Depends(get_db)],
    stage: Annotated[list[LeadStage] | None, Query(description="阶段，可多选")] = None,
    source_channel: LeadSourceChannel | None = None,
    owner_id: uuid.UUID | None = None,
    intent_space_type: IntentSpaceType | None = None,
    registered_from: IsoDate | None = None,
    registered_to: IsoDate | None = None,
    last_follow_up_from: IsoDate | None = None,
    last_follow_up_to: IsoDate | None = None,
    will_recycle_soon: bool = Query(default=False, description=f"距自动回收不超过 {SETTINGS.recycle_soon_days} 天"),
    keyword: Annotated[str | None, Query(max_length=64, description="企业名或联系人模糊匹配")] = None,
    sort_by: Literal["registered_at", "last_follow_up_at", "stage"] = "registered_at",
    order: Literal["asc", "desc"] = "desc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE, description="每页条数，最大 100")] = 20,
) -> LeadListResponse:
    filters = svc.ListFilters(
        stages=tuple(s.value for s in stage or ()),
        source_channel=source_channel.value if source_channel else None,
        owner_id=owner_id,
        intent_space_type=intent_space_type.value if intent_space_type else None,
        registered_from=registered_from,
        registered_to=registered_to,
        last_follow_up_from=last_follow_up_from,
        last_follow_up_to=last_follow_up_to,
        will_recycle_soon=will_recycle_soon,
        keyword=keyword,
        sort_by=sort_by,
        order=order,
        page=page,
        page_size=page_size,
    )
    return LeadListResponse(**svc.list_leads(db, principal, filters))


@router.get(
    "/{lead_id}",
    response_model=LeadDetailResponse,
    summary="线索详情（字段 + 阶段停留时长 + 最近 5 条跟进 + 归属日志）",
    responses={404: {"description": "不存在、已删除或不在数据范围内"}},
)
def get_lead_detail(
    lead_id: uuid.UUID,
    principal: Annotated[Principal, Depends(get_current_principal)],
    db: Annotated[Session, Depends(get_db)],
) -> LeadDetailResponse:
    return LeadDetailResponse(**svc.lead_detail(db, principal, lead_id))


@router.patch(
    "/{lead_id}",
    response_model=LeadUpdateResponse,
    summary="编辑线索（改名 / 统一社会信用代码 / 手机号时重跑撞单检测）",
    responses={
        404: {"description": "不存在、已删除或不在数据范围内"},
        409: {
            "description": "撞单检测强冲突，响应体为 detail 包装的冲突详情",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/DuplicateConflictEnvelope"}}},
        },
        422: {"description": "参数校验失败，或试图修改 registered_at / owner_id / stage"},
    },
)
def update_lead(
    lead_id: uuid.UUID,
    payload: LeadUpdateRequest,
    principal: Annotated[Principal, Depends(get_current_principal)],
    db: Annotated[Session, Depends(get_db)],
    detector: Annotated[DuplicateDetectorBase, Depends(get_detector)],
) -> LeadUpdateResponse:
    return LeadUpdateResponse(**svc.patch_lead(db, principal, lead_id, payload, detector))


@router.delete(
    "/{lead_id}",
    response_model=DeleteLeadResponse,
    summary="删除线索（仅主管与会所负责人；软删除并写操作日志）",
    responses={403: {"description": "顾问无权删除"}, 404: {"description": "不存在或不在数据范围内"}},
)
def delete_lead(
    lead_id: uuid.UUID,
    principal: Annotated[Principal, Depends(get_current_principal)],
    db: Annotated[Session, Depends(get_db)],
) -> DeleteLeadResponse:
    return DeleteLeadResponse(**svc.delete_lead(db, principal, lead_id))
