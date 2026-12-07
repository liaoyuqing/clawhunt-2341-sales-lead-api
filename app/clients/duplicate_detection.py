"""撞单检测接口桩（可注入）。

真实对接点：S2-SALES 的撞单检测服务（按 USCC / 手机号 / 企业名比对全站线索）。
本工单交付时该服务未就绪，因此提供 LocalDuplicateDetector 作为默认实现：
按归一化字段在“同 org + 未删除”的线索中比对，命中 >= 2 个字段判强冲突，命中 1 个判弱冲突。
接入真实服务时实现 DuplicateDetectorBase.check 并在 FastAPI 启动时覆盖 get_detector 依赖。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from sqlalchemy import or_, select

from ..models import Lead


class ConflictLevel(StrEnum):
    STRONG = "strong"
    WEAK = "weak"
    NONE = "none"


@dataclass(frozen=True)
class DuplicateProbe:
    company_name: str | None = None
    uscc: str | None = None
    contact_mobile: str | None = None


@dataclass(frozen=True)
class DuplicateCheckResult:
    level: ConflictLevel
    matched_lead_ids: tuple[uuid.UUID, ...] = ()
    reason: str | None = None


class DuplicateDetectorBase(Protocol):
    def check(
        self, session, *, org_id: uuid.UUID, exclude_lead_id: uuid.UUID | None, probe: DuplicateProbe
    ) -> DuplicateCheckResult: ...


class LocalDuplicateDetector:
    """默认实现：本地比对，不发任何外网请求。"""

    def check(self, session, *, org_id, exclude_lead_id, probe) -> DuplicateCheckResult:  # noqa: ANN001
        stmt = select(Lead.id).where(Lead.org_id == org_id, Lead.deleted_at.is_(None))
        if exclude_lead_id is not None:
            stmt = stmt.where(Lead.id != exclude_lead_id)
        conditions = []
        if probe.uscc:
            conditions.append(Lead.uscc == probe.uscc)
        if probe.contact_mobile:
            conditions.append(Lead.contact_mobile == probe.contact_mobile)
        if probe.company_name:
            conditions.append(Lead.company_name == probe.company_name)
        if not conditions:
            return DuplicateCheckResult(ConflictLevel.NONE)
        rows = list(session.execute(stmt.where(or_(*conditions))).scalars())
        if not rows:
            return DuplicateCheckResult(ConflictLevel.NONE)
        if len(conditions) >= 2:
            return DuplicateCheckResult(ConflictLevel.STRONG, tuple(rows), "多个字段与既有线索重复")
        return DuplicateCheckResult(ConflictLevel.WEAK, tuple(rows), "单个字段与既有线索重复")
