"""交付物：OpenAPI 描述与仓库内导出的 docs/openapi.json 必须一致（夹具已在导入时注入测试密钥）。"""
from __future__ import annotations

import json
from pathlib import Path

from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_openapi_has_four_lead_operations():
    spec = create_app().openapi()
    paths = spec["paths"]
    assert set(paths["/api/sales/leads"]) == {"get"}
    assert set(paths["/api/sales/leads/{lead_id}"]) == {"get", "patch", "delete"}
    params = {p["name"] for p in paths["/api/sales/leads"]["get"]["parameters"]}
    assert {"stage", "source_channel", "owner_id", "intent_space_type", "registered_from", "registered_to",
            "last_follow_up_from", "last_follow_up_to", "will_recycle_soon", "keyword", "sort_by", "order",
            "page", "page_size"} <= params
    assert "LeadListItem" in spec["components"]["schemas"]
    assert "LeadUpdateRequest" in spec["components"]["schemas"]


def test_exported_openapi_matches_runtime():
    exported = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))
    runtime = create_app().openapi()
    runtime = json.loads(json.dumps(runtime, ensure_ascii=False, sort_keys=True))
    assert exported == runtime, "docs/openapi.json 与运行时不一致，请重新执行 python -m app.scripts.export_openapi"


def test_openapi_page_size_bound_documented():
    spec = create_app().openapi()
    p = [x for x in spec["paths"]["/api/sales/leads"]["get"]["parameters"] if x["name"] == "page_size"][0]
    assert p["schema"]["maximum"] == 100


def test_openapi_declares_session_token_auth():
    """身份只来自 X-Session 令牌：OpenAPI 里声明了该安全方案，且没有任何身份头参数。"""
    spec = create_app().openapi()
    schemes = spec["components"]["securitySchemes"]
    assert schemes["SessionToken"]["type"] == "apiKey"
    assert schemes["SessionToken"]["name"] == "X-Session"
    header_params = {p["name"] for p in spec["paths"]["/api/sales/leads"]["get"]["parameters"]}
    assert not {"X-User-Id", "X-Role", "X-Permissions"} & header_params
