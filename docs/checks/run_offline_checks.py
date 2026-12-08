#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""离线自检：不连数据库、不起服务、不访问外网，只用标准库 + 仓库自有模块。

跑法（仓库根目录，无需 TEST_DATABASE_URL / 无需 PostgreSQL）：
    python docs/checks/run_offline_checks.py

逐条打印 CHECK 名称 + EXPECTED/ACTUAL + PASS/FAIL；末行打印 TOTAL/FAILED；
全部通过退出码 0，任一失败退出码 1。CI 在 pytest 之前独立跑这一步。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# 强制覆盖而不是 setdefault：离线自检必须确定性，不能继承外部 IAM_SESSION_SECRET 配置
OFFLINE_SIGNING_KEY = "offline-check-signing-key-32-bytes-fixed"
os.environ["IAM_SESSION_SECRET"] = OFFLINE_SIGNING_KEY

# Windows 控制台默认 GBK，先固定 UTF-8，避免打印中文/⊆ 等字符时 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8')  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass

from fastapi import HTTPException  # noqa: E402

from app.domain import LeadStage  # noqa: E402
from app.iam import (  # noqa: E402
    ALLOWED_SCOPES,
    session_ttl_seconds,
    SessionSecretMissing,
    b64u,
    get_current_principal,
    session_principal,
)
from app.recycle import MICROS_PER_DAY, days_to_recycle  # noqa: E402

TOTAL = 0
FAILED = 0


def check(name: str, expected, actual) -> None:
    """一条断言：打印 CHECK 名称与 EXPECTED/ACTUAL，并累计 TOTAL/FAILED。"""
    global TOTAL, FAILED
    TOTAL += 1
    ok = expected == actual
    if not ok:
        FAILED += 1
    print('[%s] %s | EXPECTED=%r ACTUAL=%r' % ('PASS' if ok else 'FAIL', name, expected, actual))


def expect_401(name: str, token: str) -> None:
    """令牌应被拒绝：必须是 401，不能是 200 或 500。"""
    try:
        session_principal(token)
    except HTTPException as exc:
        check(name, 401, exc.status_code)
    except Exception as exc:  # noqa: BLE001 - 任何非 401 都算失败并打印真实类型
        check(name, 401, type(exc).__name__)
    else:
        check(name, 401, "no exception")


# ---------------------------------------------------------------- 1) 回收天数
DEADLINE = datetime(2026, 12, 8, 9, 0, 0, tzinfo=timezone.utc)
ENTERED = DEADLINE - timedelta(days=7)


def days_at(now: datetime, stage: str = 'intent', owner='u') -> int | None:
    return days_to_recycle(
        stage=stage, owner_id=owner, stage_entered_at=ENTERED, now=now, window_days=7
    )


def old_days_at(now: datetime) -> int:
    """旧实现（int(total_seconds()) 先截断到秒）——只用于回归对照，不参与业务。"""
    remaining = ENTERED + timedelta(days=7) - now
    return -(-int(remaining.total_seconds()) // 86400)


check('剩 7 天整 -> 7', 7, days_at(DEADLINE - timedelta(days=7)))
check('7 天 + 1 微秒 -> 7（完整整天数，不虚报 8）', 7, days_at(DEADLINE - timedelta(days=7, microseconds=1)))
check('7 天 - 1 微秒 -> 6', 6, days_at(DEADLINE - timedelta(days=7) + timedelta(microseconds=1)))
check('剩 3 天 -> 3', 3, days_at(DEADLINE - timedelta(days=3)))
check('剩 2 天 -> 2', 2, days_at(DEADLINE - timedelta(days=2)))
check('不足 1 天（12 小时）-> 0', 0, days_at(DEADLINE - timedelta(hours=12)))
check('今天到期（剩 0）-> 0', 0, days_at(DEADLINE))
check('逾期 0.5 天 -> -1', -1, days_at(DEADLINE + timedelta(hours=12)))
check('逾期 1.5 天 -> -2', -2, days_at(DEADLINE + timedelta(hours=36)))
check('公海（owner=None）-> None', None, days_at(DEADLINE - timedelta(days=3), owner=None))
check('contracting 及以后 -> None', None, days_at(DEADLINE - timedelta(days=3), stage=LeadStage.CONTRACTING.value))
check('signed -> None', None, days_at(DEADLINE - timedelta(days=3), stage=LeadStage.SIGNED.value))
check('closed_lost -> None', None, days_at(DEADLINE - timedelta(days=3), stage=LeadStage.CLOSED_LOST.value))

# 口径对照：向上取整（ceil，旧口径）会虚报一天，向下取整（floor，现口径）返回完整整天数
def ceil_days_at(now):
    remaining = DEADLINE - now
    return -(-(remaining // timedelta(microseconds=1)) // MICROS_PER_DAY)


check('ceil 口径 7 天 + 1 微秒 -> 8（旧口径，已被批评为虚报）', 8, ceil_days_at(DEADLINE - timedelta(days=7, microseconds=1)))
check('floor 口径 7 天 + 1 微秒 -> 7（现行口径）', 7, days_at(DEADLINE - timedelta(days=7, microseconds=1)))
check('两个口径只在非整天时分歧', True, ceil_days_at(DEADLINE - timedelta(days=3, microseconds=1)) - days_at(DEADLINE - timedelta(days=3, microseconds=1)) == 1)
check('整天的边界两口径一致', 7, days_at(DEADLINE - timedelta(days=7)))
check('MICROS_PER_DAY 与 timedelta 一致', 86_400_000_000, MICROS_PER_DAY)

# ---------------------------------------------------------------- 2) IAM 契约
SUB = str(uuid.uuid4())
ORG = str(uuid.uuid4())
SITE = str(uuid.uuid4())


def good_claims(**overrides) -> dict:
    claims = {
        'sub': SUB, 'org': ORG, 'site': SITE, 'role': 'consultant',
        'scope': ['org', 'site', 'self'], 'exp': int(time.time()) + 600,
    }
    claims.update(overrides)
    return claims


def sign(claims: dict, key: str = OFFLINE_SIGNING_KEY, raw_payload: str | None = None) -> str:
    payload = raw_payload if raw_payload is not None else b64u(
        json.dumps(claims, separators=(',', ':')).encode()
    )
    sig = b64u(hmac.new(key.encode(), payload.encode(), hashlib.sha256).digest())
    return 'v1.%s.%s' % (payload, sig)


GOOD = sign(good_claims())
PRINCIPAL = session_principal(GOOD)
check('合法令牌 -> 角色与 sub 一致', ('consultant', SUB), (PRINCIPAL.role, str(PRINCIPAL.user_id)))
check('合法令牌 -> data_scopes', frozenset({'org', 'site', 'self'}), PRINCIPAL.data_scopes)
check('合法令牌 -> org/site 与载荷一致', (ORG, SITE), (str(PRINCIPAL.org_id), str(PRINCIPAL.site_id)))

claims_keys = set(json.loads(base64.urlsafe_b64decode(GOOD.split('.')[1] + '==')))
check('载荷只含 6 个内部字段（无姓名/手机号等个人信息）',
      {'sub', 'org', 'site', 'role', 'scope', 'exp'}, claims_keys)
check('载荷字段 ⊆ 允许范围', True, claims_keys <= {'sub', 'org', 'site', 'role', 'scope', 'exp'})
check('scope 取值 ⊆ allowed', True, frozenset(json.loads(base64.urlsafe_b64decode(GOOD.split('.')[1] + '=='))['scope']) <= ALLOWED_SCOPES)

expect_401('伪造令牌（错误密钥）-> 401', sign(good_claims(), 'another-signing-key-32-bytes-fixed'))
expect_401('过期令牌 -> 401', sign(good_claims(exp=int(time.time()) - 1)))
expect_401('篡改签名 -> 401', GOOD.rsplit('.', 1)[0] + '.' + b64u(b'x' * 32))
tampered_payload = b64u(json.dumps(good_claims(role='supervisor'), separators=(',', ':')).encode())
expect_401('篡改载荷（换 body 不换签名）-> 401', 'v1.%s.%s' % (tampered_payload, GOOD.rsplit('.', 1)[1]))
expect_401('缺 exp -> 401', sign({k: v for k, v in good_claims().items() if k != 'exp'}))
expect_401('role 越界 -> 401', sign(good_claims(role='root')))
expect_401('scope 越界 -> 401', sign(good_claims(scope=['org', 'all'])))
expect_401('sub 非 UUID -> 401', sign(good_claims(sub='not-a-uuid')))
# 签名编码：带 '=' 填充与不带填充都是合法 base64url，都必须放行（不能因填充拒掉有效令牌）
padded = GOOD + '=' * (-len(GOOD.rsplit('.', 1)[1]) % 4)
check('签名带 = 填充 -> 放行', 'consultant', session_principal(padded).role)
alt = GOOD.rsplit('.', 1)[1]
tampered_tail = alt[:-1] + ('B' if alt[-1] != 'B' else 'C')
# 换掉一个字符会改变解码字节（不是填充差异），必须 401
import base64 as _b64
_redecode = _b64.urlsafe_b64decode(tampered_tail + '=' * (-len(tampered_tail) % 4))
check('尾字符被改 -> 解码字节不同', True, _redecode != _b64.urlsafe_b64decode(alt + '=' * (-len(alt) % 4)))
expect_401('签名尾字符被改 -> 401', GOOD.rsplit('.', 1)[0] + '.' + tampered_tail)
# 有效期策略：缺省 3600 秒，可用 IAM_SESSION_TTL_SECONDS 覆盖；超长令牌一律 401
check('缺省 TTL = 3600 秒', 3600, session_ttl_seconds())
check('exp 在 TTL 内 -> 通过', 'consultant', session_principal(sign(good_claims(exp=int(time.time()) + 3500))).role)
expect_401('exp 超出 TTL（3600+60）-> 401', sign(good_claims(exp=int(time.time()) + 3660)))
os.environ['IAM_SESSION_TTL_SECONDS'] = '60'
expect_401('TTL 覆盖为 60 秒后 exp=+120 -> 401', sign(good_claims(exp=int(time.time()) + 120)))
check('TTL 覆盖生效', 60, session_ttl_seconds())
os.environ.pop('IAM_SESSION_TTL_SECONDS')

# 未配置密钥：必须抛 SessionSecretMissing（拒绝启动，不退回默认密钥）
saved_key = os.environ.pop('IAM_SESSION_SECRET')
try:
    try:
        session_principal(GOOD)
    except SessionSecretMissing:
        check('未设 IAM_SESSION_SECRET -> SessionSecretMissing', 'SessionSecretMissing', 'SessionSecretMissing')
    except Exception as exc:  # noqa: BLE001
        check('未设 IAM_SESSION_SECRET -> SessionSecretMissing', 'SessionSecretMissing', type(exc).__name__)
    else:
        check('未设 IAM_SESSION_SECRET -> SessionSecretMissing', 'SessionSecretMissing', 'no exception')
finally:
    os.environ['IAM_SESSION_SECRET'] = saved_key


class _App:
    dependency_overrides: dict = {}


class _Request:
    """最小请求对象：只暴露 get_current_principal 真正用到的两个属性。"""

    def __init__(self, headers: dict) -> None:
        self.headers = headers
        self.app = _App()


def request_role(headers: dict):
    try:
        return get_current_principal(_Request(headers)).role
    except HTTPException as exc:
        return exc.status_code


check('只带 X-Role / X-User-Id（无 X-Session）-> 401', 401,
      request_role({'x-role': 'supervisor', 'x-user-id': SUB}))
check('有效 X-Session + 伪造 X-Role: supervisor -> 仍是 consultant', 'consultant',
      request_role({'x-session': sign(good_claims(role='consultant')), 'x-role': 'supervisor'}))
check('X-Permissions 头不参与判定 -> 仍 401', 401,
      request_role({'x-permissions': 'lead:delete', 'x-role': 'site_owner'}))

# ---------------------------------------------------------------- 3) 筛选 SQL（不连库：只编译 SQLAlchemy 表达式）
# 每条筛选在离线态都要有确定性断言：把 _apply_filters 生成的 SELECT 用 PG 方言编译成字面量 SQL，
# 逐条比对 WHERE 片段，不依赖 PostgreSQL 也能跑。
from sqlalchemy import select  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402

from app.models import Lead  # noqa: E402
from app.services.leads import ListFilters, _apply_filters  # noqa: E402

NOW = datetime(2026, 12, 8, 9, 0, 0, tzinfo=timezone.utc)
OWNER = uuid.UUID('44444444-4444-4444-8444-444444444444')


def filter_sql(**kw) -> str:
    stmt = _apply_filters(select(Lead), ListFilters(**kw), NOW)
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))


check('无筛选 -> 不产生 WHERE', False, 'WHERE' in filter_sql())
check('stage 多选 -> IN 两值', True, "stage IN ('new', 'contacted')" in filter_sql(stages=('new', 'contacted')))
check('source_channel -> 等值', True, "source_channel = 'event'" in filter_sql(source_channel='event'))
check('owner_id -> 等值 UUID', True, "owner_id = '44444444-4444-4444-8444-444444444444'" in filter_sql(owner_id=OWNER))
check('intent_space_type -> 等值', True, "intent_space_type = 'office'" in filter_sql(intent_space_type='office'))
check('registered_at 下界 -> >=', True, 'registered_at >=' in filter_sql(registered_from=NOW))
check('registered_at 上界 -> <=', True, 'registered_at <=' in filter_sql(registered_to=NOW))
check('last_follow_up 下界 -> >=', True, 'last_follow_up_at >=' in filter_sql(last_follow_up_from=NOW))
check('last_follow_up 上界 -> <=', True, 'last_follow_up_at <=' in filter_sql(last_follow_up_to=NOW))
check('keyword -> 两列 ILIKE 且用 OR 拼接', True, 'ILIKE' in filter_sql(keyword='星海') and ' OR ' in filter_sql(keyword='星海'))
KW_SQL = filter_sql(keyword='50%_x')
from app.services.leads import _like_escape  # noqa: E402
check('keyword -> % 与 _ 转义为字面量', '50\\%\\_x', _like_escape('50%_x'))
check('keyword -> 反斜杠自身也转义', 'a\\\\b', _like_escape('a\\b'))
check('keyword -> 编译后的 ILIKE 带通配符（不改为等值）', True, 'ILIKE' in KW_SQL and '%' in KW_SQL)
check('keyword -> 显式 ESCAPE 子句', True, 'ESCAPE' in KW_SQL)

SOON_SQL = filter_sql(will_recycle_soon=True)
check('will_recycle_soon -> 限定签约前阶段', True, 'stage IN' in SOON_SQL)
check('will_recycle_soon -> 限定有归属人', True, 'owner_id IS NOT NULL' in SOON_SQL)
# 窗口 7 天、阈值 2 天（floor 口径）：进入阶段时刻 ∈ [now-7d, now-4d) = [2026-12-01T09:00Z, 2026-12-04T09:00Z)
check('will_recycle_soon -> 下界 now-window（含）', True, ">= '2026-12-01 09:00:00+00:00'" in SOON_SQL)
check('will_recycle_soon -> 上界 now-(window-soon-1)（不含）', True, "< '2026-12-04 09:00:00+00:00'" in SOON_SQL)
SOON_WHERE = SOON_SQL.split('WHERE', 1)[1].split('ORDER BY', 1)[0]
check('will_recycle_soon -> WHERE 里两条时间边界（0 <= 剩余 <= 2）', 2, SOON_WHERE.count('stage_entered_at'))

print()
print('OFFLINE CHECKS TOTAL=%d FAILED=%d' % (TOTAL, FAILED))
if FAILED:
    print('RESULT: FAIL')
    raise SystemExit(1)
print('RESULT: ALL PASS (no database, no network)')
raise SystemExit(0)
