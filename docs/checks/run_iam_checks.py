#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""IAM 契约自检：不用数据库、不起服务，直接打 session_principal 与依赖函数。

跑法（仓库根目录）：
    python docs/checks/run_iam_checks.py
期望：最后一行打印 IAM CHECKS 8/8 OK，进程退出码 0。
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("IAM_SESSION_SECRET", "test-secret-32-bytes-fixed")

from fastapi import FastAPI, HTTPException  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from app.iam import (  # noqa: E402
    SessionSecretMissing,
    b64u,
    get_current_principal,
    session_principal,
)

# Windows 控制台默认 GBK，先固定 UTF-8，避免打印中文时 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8')  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass

SECRET = os.environ["IAM_SESSION_SECRET"].encode()
SUB = str(uuid.uuid4())
ORG = str(uuid.uuid4())
SITE = str(uuid.uuid4())


def sign(claims, secret=None, raw_payload=None):
    payload = raw_payload if raw_payload is not None else b64u(json.dumps(claims, separators=(",", ":")).encode())
    sig = b64u(hmac.new(secret or SECRET, payload.encode(), hashlib.sha256).digest())
    return "v1.%s.%s" % (payload, sig)


def good_claims(**kw):
    claims = {"sub": SUB, "org": ORG, "site": SITE, "role": "consultant",
              "scope": ["org", "site", "self"], "exp": int(time.time()) + 600}
    claims.update(kw)
    return claims


def expect_401(label, token):
    try:
        session_principal(token)
    except HTTPException as exc:
        assert exc.status_code == 401, (label, exc.status_code)
        return
    raise AssertionError(label + ": 应返回 401，实际通过")


def main() -> int:
    ok = 0

    principal = session_principal(sign(good_claims()))
    assert principal.role == "consultant" and str(principal.user_id) == SUB and str(principal.org_id) == ORG
    assert principal.data_scopes == frozenset({"org", "site", "self"})
    ok += 1
    print("[1/8] 合法令牌 -> Principal 字段与载荷一致")

    expect_401("错误密钥", sign(good_claims(), secret=b"another-secret-32-bytes-fixed"))
    expect_401("已过期", sign(good_claims(exp=int(time.time()) - 1)))
    expect_401("缺 exp", sign({k: v for k, v in good_claims().items() if k != "exp"}))
    expect_401("篡改载荷", sign(good_claims()) .rsplit(".", 1)[0] + "." + b64u(b"x" * 32))
    expect_401("段数不足", "v1.onlypayload")
    expect_401("版本不符", sign(good_claims()).replace("v1.", "v2.", 1))
    ok += 1
    print("[2/8] 错误密钥 / 过期 / 缺 exp / 篡改签名 / 段数不足 / 版本不符 -> 401")

    for role in ("root", "admin", "", "SUPERVISOR"):
        expect_401("未知角色 " + repr(role), sign(good_claims(role=role)))
    ok += 1
    print("[3/8] role 不在 ROLE_RANK 内 -> 401")

    for scope in (["org", "all"], ["*"]):
        expect_401("越界 scope " + repr(scope), sign(good_claims(scope=scope)))
    ok += 1
    print("[4/8] scope 越出 {self, site, org} -> 401")

    for field in ("sub", "org", "site"):
        claims = good_claims()
        claims.pop(field)
        expect_401("缺字段 " + field, sign(claims))
    expect_401("字段非 UUID", sign(good_claims(org="not-a-uuid")))
    ok += 1
    print("[5/8] 载荷缺 sub/org/site 或非 UUID -> 401")

    assert not hasattr(__import__("app.iam", fromlist=["x"]), "header_principal")
    ok += 1
    print("[6/8] app.iam 已无 header_principal")

    from fastapi import Depends  # noqa: E402

    app = FastAPI()

    @app.get('/api/sales/leads')
    def _leads(principal=Depends(get_current_principal)):  # noqa: ANN001, ANN202
        return {'role': principal.role}

    with TestClient(app) as c:
        r = c.get('/api/sales/leads', headers={'X-Role': 'supervisor', 'X-User-Id': SUB})
        assert r.status_code == 401, r.status_code
        token = sign(good_claims(role='consultant'))
        r2 = c.get('/api/sales/leads', headers={'X-Session': token, 'X-Role': 'supervisor'})
        assert r2.status_code == 200 and r2.json()['role'] == 'consultant', r2.text
    ok += 1
    print("[7/8] 只带 X-Role / X-User-Id（无 X-Session）-> 401，头不被当作身份")

    saved = os.environ.pop("IAM_SESSION_SECRET")
    try:
        session_principal(sign(good_claims()))
    except SessionSecretMissing:
        ok += 1
        print("[8/8] 未设 IAM_SESSION_SECRET -> SessionSecretMissing（拒绝启动，不退回默认密钥）")
    else:
        raise AssertionError("缺密钥应 SessionSecretMissing")
    finally:
        os.environ["IAM_SESSION_SECRET"] = saved

    print("IAM CHECKS %d/8 OK" % ok)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
