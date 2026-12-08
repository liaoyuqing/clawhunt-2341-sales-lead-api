"""days_to_recycle 的微秒级边界：旧实现按 int(total_seconds()) 截断会少算 1 天。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.recycle import MICROS_PER_DAY, days_to_recycle

OWNER = uuid.UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 12, 8, 12, 0, 0, 123456, tzinfo=UTC)
WINDOW = 7
ONE_DAY_US = MICROS_PER_DAY


def _remaining(stage: str, remaining_us: int, owner=OWNER):
    """让回收时刻恰好落在 now + remaining_us（微秒）处。"""
    entered = NOW + timedelta(microseconds=remaining_us) - timedelta(days=WINDOW)
    return days_to_recycle(
        stage=stage, owner_id=owner, stage_entered_at=entered, now=NOW, window_days=WINDOW
    )


@pytest.mark.parametrize(
    ("case", "remaining_us", "expected"),
    [
        ("remaining-7d-exact", 7 * ONE_DAY_US, 7),
        ("remaining-7d-plus-1us", 7 * ONE_DAY_US + 1, 8),
        ("remaining-7d-minus-1us", 7 * ONE_DAY_US - 1, 7),
        ("remaining-3d-exact", 3 * ONE_DAY_US, 3),
        ("remaining-2d-exact", 2 * ONE_DAY_US, 2),
        ("remaining-1us", 1, 1),
        ("remaining-under-1d", 3 * 3600 * 1_000_000, 1),
        ("due-now-zero", 0, 0),
        ("overdue-half-day", -(12 * 3600 * 1_000_000), 0),
        ("overdue-1d-12h", -(ONE_DAY_US + 12 * 3600 * 1_000_000), -1),
        ("overdue-1d-minus-1us", -(ONE_DAY_US - 1), 0),
        ("overdue-2d-exact", -2 * ONE_DAY_US, -2),
    ],
)
def test_days_to_recycle_microsecond_boundaries(case, remaining_us, expected):
    assert _remaining("contacted", remaining_us) == expected


@pytest.mark.parametrize("stage", ["contracting", "signed", "closed_won", "closed_lost", "pool"])
def test_days_to_recycle_non_recyclable_stages_are_null(stage):
    assert _remaining(stage, 3 * ONE_DAY_US) is None


def test_days_to_recycle_pool_without_owner_is_null():
    assert _remaining("new", 3 * ONE_DAY_US, owner=None) is None


def test_days_to_recycle_sub_second_no_longer_truncated():
    """回归：旧实现 int(total_seconds()) 在 7 天 + 1 微秒处给 7，新实现给 8。"""
    entered = NOW + timedelta(microseconds=7 * ONE_DAY_US + 1) - timedelta(days=WINDOW)
    remaining = entered + timedelta(days=WINDOW) - NOW
    assert remaining.total_seconds() * 1_000_000 == 7 * ONE_DAY_US + 1
    assert days_to_recycle(
        stage="intent", owner_id=OWNER, stage_entered_at=entered, now=NOW, window_days=WINDOW
    ) == 8
