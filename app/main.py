"""FastAPI 应用装配。"""
from __future__ import annotations

from fastapi import FastAPI

from .api import leads as leads_api
from .iam import _session_secret
from .settings import SETTINGS


def create_app() -> FastAPI:
    app = FastAPI(
        title="会员空间平台 · 招商线索接口（S3-SALES-006）",
        version="1.0.0",
        description=("线索列表 / 详情 / 编辑 / 删除。当前用户与数据范围由 S2-IAM 接口桩提供（只认 X-Session 签名令牌，角色与 scope 取自验签后的载荷），"
                     "撞单检测同样为可注入接口桩。"),
    )
    _session_secret()  # 启动即校验：缺 IAM_SESSION_SECRET 直接抛 SessionSecretMissing，不退回默认密钥
    app.include_router(leads_api.router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict:
        return {"status": "ok", "recycle_window_days": SETTINGS.recycle_window_days}

    return app


app = create_app()
