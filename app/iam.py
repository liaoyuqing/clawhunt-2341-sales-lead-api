"""S2-IAM 接口桩（可注入）。

真实项目里当前用户、角色与数据范围由 S2-IAM 服务签发（网关验签后注入请求上下文）。
本工单依赖 S2-IAM 尚未交付，因此这里用 FastAPI 依赖实现同形接口：

  * 默认实现 `header_principal` 从请求头 X-User-Id / X-Role / X-Permissions 读取；
  * 应用启动时可用 `app.dependency_overrides[get_current_principal]` 注入别的实现；
  * 真实对接点：把 `header_principal` 换成调用 S2-IAM 的 token 解析接口即可，
    下游 `require_data_scope()` 与路由代码无需改动。

数据范围语义：主管及以上（supervisor / site_owner）看全量；顾问只看自己名下的线索。
不支持的数据范围一律拒绝，不做“静默放宽”。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status

from .domain import ROLE_RANK, Role

SCOPE_SELF = "self"
SCOPE_SITE = "site"
SCOPE_ORG = "org"
ALLOWED_SCOPES = frozenset({SCOPE_SELF, SCOPE_SITE, SCOPE_ORG})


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


def header_principal(request: Request) -> Principal:
    headers = request.headers
    user_id = headers.get("x-user-id", "").strip()
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="IAM 桩：缺少 X-User-Id")
    role = headers.get("x-role", "").strip()
    if role not in ROLE_RANK:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="IAM 桩：X-Role 不合法")
    raw_scopes = headers.get("x-permissions", "").strip()
    scopes = frozenset(s for s in raw_scopes.split(",") if s) or frozenset({SCOPE_SELF})
    if not scopes <= ALLOWED_SCOPES:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="IAM 桩：X-Permissions 含未知数据范围")
    return Principal(
        user_id=_parse_uuid(user_id, "X-User-Id"),
        org_id=_parse_uuid(headers.get("x-org-id", ""), "X-Org-Id"),
        site_id=_parse_uuid(headers.get("x-site-id", ""), "X-Site-Id"),
        role=role,
        data_scopes=scopes,
    )


def get_current_principal(request: Request) -> Principal:
    """FastAPI 依赖；测试与应用可用 dependency_overrides 替换。"""
    override = request.app.dependency_overrides.get(get_current_principal)
    if override is not None:
        return override(request)
    return header_principal(request)


def require_data_scope(principal: Principal, owner_id: uuid.UUID) -> None:
    """单个对象的数据范围校验；越权与不存在同样返回 404，避免探测。"""
    if not principal.is_supervisor_or_above and owner_id != principal.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="线索不存在")
