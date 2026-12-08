"""Domain constants: lead stages, recycle rules and channel / space enumerations."""
from __future__ import annotations

from enum import StrEnum


class LeadStage(StrEnum):
    NEW = "new"
    CONTACTED = "contacted"
    VISITED = "visited"
    INTENT = "intent"
    # 签约中以及之后的阶段不再参与自动回收
    CONTRACTING = "contracting"
    SIGNED = "signed"
    CLOSED_WON = "closed_won"  # 签约成交
    CLOSED_LOST = "closed_lost"  # 明确流失
    LOST = "lost"
    POOL = "pool"  # 公海线索


# 自动回收只在签约前阶段生效；contracting 与更后阶段以及公海都返回空
RECYCLABLE_STAGES: tuple[LeadStage, ...] = (
    LeadStage.NEW,
    LeadStage.CONTACTED,
    LeadStage.VISITED,
    LeadStage.INTENT,
)

STAGE_ORDER: dict[str, int] = {s.value: i for i, s in enumerate(LeadStage)}


class Role(StrEnum):
    CONSULTANT = "consultant"
    SUPERVISOR = "supervisor"
    SITE_OWNER = "site_owner"


ROLE_RANK: dict[str, int] = {
    Role.CONSULTANT.value: 10,
    Role.SUPERVISOR.value: 20,
    Role.SITE_OWNER.value: 30,
}


class LeadSourceChannel(StrEnum):
    EVENT = "event"
    REFERRAL = "referral"
    INBOUND_FORM = "inbound_form"
    PHONE = "phone"


class IntentSpaceType(StrEnum):
    OFFICE = "office"
    MEETING_ROOM = "meeting_room"
    EVENT_HALL = "event_hall"


class FollowUpMethod(StrEnum):
    CALL = "call"
    VISIT = "visit"
    WECHAT = "wechat"


def is_recyclable(stage: str, owner_id) -> bool:
    """自动回收只对签约前且有归属人的线索生效。"""
    if owner_id is None:
        return False
    return stage in RECYCLABLE_STAGES
