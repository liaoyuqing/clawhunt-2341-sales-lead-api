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
    """待判重的字段值；None 表示本次没有改这个字段，不参与比对。"""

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
    """默认实现：本地比对，不发任何外网请求。逐字段计分，命中 >= 2 个不同字段才判强冲突。"""

    def check(self, session, *, org_id, exclude_lead_id, probe) -> DuplicateCheckResult:  # noqa: ANN001
        fields = {
            "uscc": probe.uscc,
            "contact_mobile": probe.contact_mobile,
            "company_name": probe.company_name,
        }
        active = {name: value for name, value in fields.items() if value}
        if not active:
            return DuplicateCheckResult(ConflictLevel.NONE)
        stmt = select(Lead).where(Lead.org_id == org_id, Lead.deleted_at.is_(None))
        if exclude_lead_id is not None:
            stmt = stmt.where(Lead.id != exclude_lead_id)
        stmt = stmt.where(or_(*[getattr(Lead, name) == value for name, value in active.items()]))
        scored = []
        for row in session.execute(stmt).scalars():
            hits = [name for name, value in active.items() if getattr(row, name) == value]
            if hits:
                scored.append((len(hits), row.id))
        if not scored:
            return DuplicateCheckResult(ConflictLevel.NONE)
        best = max(hits for hits, _ in scored)
        matched = tuple(lead_id for hits, lead_id in sorted(scored, key=lambda x: (-x[0], str(x[1]))) if hits == best)
        if best >= 2:
            return DuplicateCheckResult(ConflictLevel.STRONG, matched, "同一线索命中 " + str(best) + " 个字段")
        return DuplicateCheckResult(ConflictLevel.WEAK, matched, "同一线索命中 1 个字段")
