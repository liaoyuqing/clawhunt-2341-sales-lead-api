"""S2-IAM 接口桩（可注入）：身份只从已验签的会话令牌解析。

真实项目里当前用户、角色与数据范围由 S2-IAM 服务签发（网关验签后注入请求上下文）。
本工单依赖 S2-IAM 尚未交付，因此这里用 FastAPI 依赖实现同形接口：

  * 网关只透传一个会话令牌请求头 X-Session，格式 v1.<base64url(payload)>.<base64url(hmac_sha256)>；
  * HMAC 密钥只从环境变量 IAM_SESSION_SECRET 读取，未配置时服务直接拒绝启动（无默认值）；
  * 客户端提交的 X-User-Id / X-Role / X-Permissions 等身份头一律不读，伪造角色无效；
  * 真实对接点：把 session_principal 换成调用 S2-IAM 的令牌解析接口即可，下游数据范围与路由代码无需改动。

数据范围语义：主管及以上（supervisor / site_owner）看全量；顾问只看自己名下的线索。
不支持的数据范围一律拒绝，不做“静默放宽”。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import HTTPException, Request, status

from .domain import ROLE_RANK, Role

SESSION_HEADER = "X-Session"
SECRET_ENV = "IAM_SESSION_SECRET"
TOKEN_PREFIX = "v1"
SCOPE_SELF = "self"
SCOPE_ORG = "org"
ALLOWED_SCOPES = frozenset({"self", "org", "all"})


class SessionSecretMissing(RuntimeError):
    """没有配置 IAM_SESSION_SECRET 时拒绝启动，避免退化成“谁都验得过”。"""


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    role: str
    data_scopes: frozenset[str] = field(default_factory=lambda: frozenset({SCOPE_SELF}))
    expires_at: datetime | None = None

    @property
    def rank(self) -> int:
        return ROLE_RANK.get(self.role, 0)

    @property
    def is_supervisor_or_above(self) -> bool:
        return self.rank >= ROLE_RANK[Role.SUPERVISOR.value]


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def get_session_secret() -> str:
    secret = os.environ.get(SECRET_ENV, "").strip()
    if not secret:
        raise SessionSecretMissing(f"缺环境变量 {SECRET_ENV}：拒绝启动，不提供默认密钥")
    return secret


def _signature(secret: str, signing_input: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return _b64encode(digest)


def issue_session_token(claims: dict, secret: str) -> str:
    """签发函数（真实环境由 S2-IAM 用同一密钥签发；本仓库只用于测试与本地联调）。"""
    payload = _b64encode(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{TOKEN_PREFIX}.{payload}"
    return f"{signing_input}.{_signature(secret, signing_input)}"


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


def verify_session_token(token: str, secret: str, now: datetime | None = None) -> Principal:
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        raise _unauthorized("会话令牌格式不合法")
    signing_input = f"{parts[0]}.{parts[1]}"
    if not hmac.compare_digest(_signature(secret, signing_input), parts[2]):
        raise _unauthorized("会话令牌签名校验失败")
    try:
        claims = json.loads(_b64decode(parts[1]))
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise _unauthorized("会话令牌载荷无法解析") from exc
    try:
        principal = Principal(
            user_id=uuid.UUID(str(claims["sub"])),
            org_id=uuid.UUID(str(claims["org"])),
            site_id=uuid.UUID(str(claims.get("site", uuid.UUID(int=0)))),
            role=str(claims["role"]),
            data_scopes=frozenset(s for s in claims.get("scopes", [SCOPE_SELF]) if s),
            expires_at=datetime.fromtimestamp(int(claims["exp"]), UTC) if claims.get("exp") else None,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _unauthorized("会话令牌载荷缺少必填声明") from exc
    current = now or datetime.now(UTC)
    if principal.expires_at is not None and principal.expires_at < current:
        raise _unauthorized("会话令牌已过期")
    if principal.role not in ROLE_RANK:
        raise _unauthorized("会话令牌里的角色不合法")
    if not principal.data_scopes <= ALLOWED_SCOPES:
        raise _unauthorized("会话令牌里的数据范围不合法")
    return principal


def session_principal(request: Request) -> Principal:
    token = request.headers.get(SESSION_HEADER, "").strip()
    if not token:
        raise _unauthorized(f"IAM：缺少 {SESSION_HEADER} 会话令牌")
    return verify_session_token(token, get_session_secret())


def get_current_principal(request: Request) -> Principal:
    """FastAPI 依赖；测试与应用可用 dependency_overrides 替换成真实 S2-IAM 解析。"""
    override = request.app.dependency_overrides.get(get_current_principal)
    if override is not None:
        return override(request)
    return session_principal(request)


def require_data_scope(principal: Principal, owner_id: uuid.UUID | None) -> None:
    """单个对象的数据范围校验；越权与不存在同样返回 404，避免探测。"""
    if not principal.is_supervisor_or_above and owner_id != principal.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="线索不存在")
