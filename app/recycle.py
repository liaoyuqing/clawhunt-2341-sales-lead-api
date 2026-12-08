"""自动回收剩余天数的纯函数实现。

规则：签约前阶段（new/contacted/visited/intent）且有归属人的线索，自“进入当前阶段的时刻”
起算 RECYCLE_WINDOW_DAYS 天（默认 7 天）后未产生新跟进即被自动回收；
days_to_recycle = 距该回收时刻还剩下的**完整整天数**（精确到微秒向下取整：剩 1 天 12 小时算 1 天，
days = 0 表示今天内到期，已逾期为负数）。
公海线索（owner 为空）与 contracting 及之后阶段不参与回收，返回 None。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .domain import is_recyclable

# 一天的微秒数：全程整数微秒运算，不经过 float 除法，也不先截断到秒
MICROS_PER_DAY = 86_400_000_000
MICROS = timedelta(microseconds=1)


def recycle_deadline(stage_entered_at: datetime, window_days: int) -> datetime:
    return stage_entered_at + timedelta(days=window_days)


def _floor_days(remaining: timedelta) -> int:
    """把剩余时长换算成完整整天数（精确到微秒，向下取整，逾期为负）。"""
    remaining_us = remaining // MICROS  # timedelta 整除得到整数微秒（向负无穷取整）
    return remaining_us // MICROS_PER_DAY  # 完整的整天数：剩 1.5 天 -> 1，剩 -1 微秒 -> -1


def days_to_recycle(
    *, stage: str, owner_id, stage_entered_at: datetime, now: datetime, window_days: int
) -> int | None:
    if not is_recyclable(stage, owner_id):
        return None
    remaining = recycle_deadline(stage_entered_at, window_days) - now  # 距自动回收剩余的真实时长
    return _floor_days(remaining)


def will_recycle_soon(
    *, stage: str, owner_id, stage_entered_at: datetime, now: datetime, window_days: int, soon_days: int
) -> bool:
    """距自动回收 0 <= 剩余天数 <= soon_days（逾期未回收的不算「即将到期」）。"""
    days = days_to_recycle(
        stage=stage, owner_id=owner_id, stage_entered_at=stage_entered_at, now=now, window_days=window_days
    )
    return days is not None and 0 <= days <= soon_days
