"""Pydantic v2 请求 / 响应模型。"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .domain import FollowUpMethod, IntentSpaceType, LeadSourceChannel, LeadStage, Role

MAX_PAGE_SIZE = 100
SORT_FIELDS = ("registered_at", "last_follow_up_at", "stage")


class LeadListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    company_name: str
    uscc: str | None
    contact_name: str | None
    contact_mobile: str | None
    source_channel: LeadSourceChannel
    intent_space_type: IntentSpaceType
    stage: LeadStage
    owner_id: uuid.UUID | None
    registered_at: datetime
    last_follow_up_at: datetime | None
    stage_entered_at: datetime
    days_to_recycle: int | None = Field(
        default=None, description="距自动回收的剩余整天数；公海与 contracting 及以后阶段为空"
    )
    created_at: datetime
    updated_at: datetime


class LeadListResponse(BaseModel):
    items: list[LeadListItem]
    page: int
    page_size: int
    total: int
    total_pages: int
    filters: dict[str, str | list[str] | bool | None] = Field(
        default_factory=dict, description="本次实际生效的筛选条件回显"
    )
    sorted_by: Literal["registered_at", "last_follow_up_at", "stage"]
    order: Literal["asc", "desc"]


class FollowUpItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    followed_at: datetime
    method: FollowUpMethod
    content: str | None
    followed_by: uuid.UUID | None


class OwnershipLogItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    action: str
    from_stage: LeadStage | None
    to_stage: LeadStage | None
    from_owner_id: uuid.UUID | None
    to_owner_id: uuid.UUID | None
    operator_id: uuid.UUID | None
    remark: str | None
    created_at: datetime


class StageInfo(BaseModel):
    stage: LeadStage
    entered_at: datetime
    stay_days: int = Field(description="在当前阶段的停留整天数")
    stay_hours: int = Field(description="在当前阶段的停留小时数")


class LeadDetailResponse(BaseModel):
    data: LeadListItem
    stage_info: StageInfo
    recent_follow_ups: list[FollowUpItem] = Field(description="最近 5 条跟进，按时间倒序")
    ownership_logs: list[OwnershipLogItem] = Field(description="归属日志，按时间倒序")


IMMUTABLE_PATCH_FIELDS: tuple[str, ...] = ("registered_at", "owner_id", "stage")


class LeadUpdateRequest(BaseModel):
    """PATCH 请求体。多余字段拒绝（extra=forbid）；只读字段出现在请求体里就整体 422。"""

    model_config = ConfigDict(extra="forbid")

    company_name: str | None = Field(default=None, min_length=2, max_length=200)
    uscc: str | None = Field(default=None, pattern=r"^[0-9A-HJ-NPQRTUWXY]{2,18}$")
    contact_name: str | None = Field(default=None, max_length=64)
    contact_mobile: str | None = Field(default=None, pattern=r"^1[3-9]\d{9}$")
    source_channel: LeadSourceChannel | None = None
    intent_space_type: IntentSpaceType | None = None
    service_end_date: date | None = None
    # 只读字段：可以出现（便于客户端整体回传），但只要出现在请求体里就判 422
    registered_at: None = Field(default=None, description="不可通过本接口修改，传入即 422")
    owner_id: None = Field(default=None, description="不可通过本接口修改，传入即 422")
    stage: None = Field(default=None, description="不可通过本接口修改，传入即 422")

    @model_validator(mode="after")
    def _reject_immutable(self) -> LeadUpdateRequest:
        touched = [f for f in IMMUTABLE_PATCH_FIELDS if f in self.model_fields_set]
        if touched:
            raise ValueError("以下字段不可通过 PATCH 修改：" + ", ".join(touched))
        return self

    @field_validator("company_name", "uscc", "contact_mobile")
    @classmethod
    def _not_blank(cls, value: str | None):
        if value is not None and not value.strip():
            raise ValueError("不能为空字符串")
        return value


class DuplicateConflictDetail(BaseModel):
    field: str
    level: Literal["strong"]
    matched_lead_ids: list[uuid.UUID]
    message: str


class DuplicateConflictEnvelope(BaseModel):
    """409 响应体：FastAPI HTTPException 把 detail 包在顶层 detail 键里。"""

    detail: DuplicateConflictDetail


class LeadUpdateResponse(BaseModel):
    data: LeadListItem
    changed_fields: list[str]
    duplicate_check: Literal["none", "weak"]
    stage_info: StageInfo


class DeleteLeadResponse(BaseModel):
    id: uuid.UUID
    deleted: bool
    deleted_at: datetime
    operation_log_id: uuid.UUID


class IamStubInfo(BaseModel):
    role: Role
    scope: Literal["self", "site", "org"]
    is_supervisor_or_above: bool
