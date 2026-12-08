"""S2-IAM 接口桩（可注入）。

真实项目里当前用户、角色与数据范围由 S2-IAM 服务签发（网关验签后注入请求上下文）。
本工单依赖 S2-IAM 尚未交付，因此这里用 FastAPI 依赖实现同形接口：

  * 默认实现 `session_principal` 只认网关透传的 `X-Session` 令牌（v1.载荷.签名，HMAC-SHA256）；
  * 应用启动时可用 `app.dependency_overrides[get_current_principal]` 注入别的实现；
  * 真实对接点：把 `session_principal` 换成调用 S2-IAM 的 token 解析接口即可，
    下游 `require_data_scope()` 与路由代码无需改动。

数据范围语义：主管及以上（supervisor / site_owner）看全量；顾问只看自己名下的线索。
不支持的数据范围一律拒绝，不做“静默放宽”。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status

from .domain import ROLE_RANK, Role

SECRET_ENV = "IAM_SESSION_SECRET"  # 只从这里读密钥，缺省即拒绝启动
TTL_ENV = "IAM_SESSION_TTL_SECONDS"  # 令牌最长有效期，缺省 3600 秒（可由环境变量覆盖）
DEFAULT_SESSION_TTL_SECONDS = 3600

SESSION_HEADER = "X-Session"

SCOPE_SELF = "self"
SCOPE_SITE = "site"
SCOPE_ORG = "org"
ALLOWED_SCOPES = frozenset({SCOPE_SELF, SCOPE_SITE, SCOPE_ORG})

class SessionSecretMissing(RuntimeError):
    """缺少 IAM_SESSION_SECRET：拒绝启动，不退回任何默认密钥。"""


def session_ttl_seconds() -> int:
    """令牌最长有效期：默认 3600 秒，可用 IAM_SESSION_TTL_SECONDS 覆盖。"""
    raw = os.environ.get(TTL_ENV, "").strip()
    if not raw:
        return DEFAULT_SESSION_TTL_SECONDS
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError("IAM_SESSION_TTL_SECONDS 必须是整数秒") from exc
    if value <= 0:
        raise ValueError("IAM_SESSION_TTL_SECONDS 必须为正数")
    return value


def _session_secret() -> bytes:
    value = os.environ.get(SECRET_ENV, "")
    if not value:
        raise SessionSecretMissing("IAM_SESSION_SECRET is not configured")
    return value.encode()


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_session_token(claims: dict, secret: str) -> str:
    """按运行期同一套口径签发令牌（网关侧与测试共用）；不校验，只签名。"""
    payload = b64u(json.dumps(claims, separators=(",", ":")).encode())
    sig = b64u(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
    return "v1.%s.%s" % (payload, sig)


def session_principal(token: str) -> Principal:
    """把 X-Session 令牌解成 Principal；任何畸形、过期、签名不符都返回 401。"""
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话令牌格式不合法")
    payload, sig = parts[1], parts[2]
    expect = hmac.new(_session_secret(), payload.encode(), hashlib.sha256).digest()
    # 先解码成字节再比：避免 base64url 带/不带 '=' 填充造成的字符串不等；
    # 再用 b64u(got) == sig 强制规范形式（无填充、无多余位），杜绝同一签名两种编码都被接受。
    try:
        got = b64u_decode(sig)
        signature_ok = len(got) == len(expect) and hmac.compare_digest(expect, got) and b64u(got) == sig
    except (ValueError, TypeError):
        signature_ok = False
    if not signature_ok:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话令牌签名不匹配")
    try:
        claims = json.loads(b64u_decode(payload))
        now = int(time.time())
        exp = int(claims.get("exp", 0))
        if exp <= now:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话令牌已过期")
        if exp - now > session_ttl_seconds():
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话令牌有效期超出策略")
        scopes = frozenset(claims.get("scope") or [SCOPE_SELF])
        if not scopes <= ALLOWED_SCOPES or claims["role"] not in ROLE_RANK:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话令牌载荷不合法")
        return Principal(
            user_id=_parse_uuid(claims["sub"], "sub"),
            org_id=_parse_uuid(claims["org"], "org"),
            site_id=_parse_uuid(claims["site"], "site"),
            role=claims["role"],
            data_scopes=scopes,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话令牌缺少字段 %s" % exc) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话令牌载荷不合法") from exc

@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    role: str
    data_scopes: frozenset[str] = field(default_factory=lambda: frozenset({SCOPE_SELF}))

    @property
    def rank(self) -> int:
        return ROLE_RANK.get(self.role, 0)

    @property
    def is_supervisor_or_above(self) -> bool:
        return self.rank >= ROLE_RANK[Role.SUPERVISOR.value]


def _parse_uuid(value: str, header: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"IAM 桩：请求头 {header} 不是合法 UUID",
        ) from exc


def get_current_principal(request: Request) -> Principal:
    """FastAPI 依赖；测试与应用可用 dependency_overrides 替换。"""
    override = request.app.dependency_overrides.get(get_current_principal)
    if override is not None:
        return override(request)
    return session_principal(request.headers.get("x-session", ""))


def require_data_scope(principal: Principal, owner_id: uuid.UUID) -> None:
    """单个对象的数据范围校验；越权与不存在同样返回 404，避免探测。"""
    if not principal.is_supervisor_or_above and owner_id != principal.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="线索不存在")
