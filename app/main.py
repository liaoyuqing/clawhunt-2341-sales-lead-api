"""FastAPI 应用装配。"""
from __future__ import annotations

from fastapi import FastAPI

from .api import leads as leads_api
from .iam import get_session_secret
from .settings import SETTINGS


def create_app() -> FastAPI:
    """建应用即校验配置：缺少 IAM_SESSION_SECRET 直接抛错，服务无法启动。"""
    session_secret = get_session_secret()
    app = FastAPI(
        title="会员空间平台 · 招商线索接口（S3-SALES-006）",
        version="1.1.0",
        description=("线索列表 / 详情 / 编辑 / 删除。当前用户与数据范围由 S2-IAM 接口桩提供："
                     "只接受已验签的 X-Session 令牌（HMAC-SHA256，密钥来自 IAM_SESSION_SECRET），"
                     "不读任何客户端身份头；撞单检测同样为可注入接口桩。"),
    )
    app.state.session_secret = session_secret
    app.include_router(leads_api.router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict:
        return {"status": "ok", "recycle_window_days": SETTINGS.recycle_window_days}

    return app
