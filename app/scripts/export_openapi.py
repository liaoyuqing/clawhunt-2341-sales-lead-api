"""导出 OpenAPI 描述到 docs/openapi.json。

导出只需要建应用，不连库；但 create_app() 会校验启动配置（IAM_SESSION_SECRET）。
这里用一个仅用于“生成文档”的本地值填上，本进程不签发也不校验任何令牌。
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

DOC_ONLY_SECRET = "docs-export-only-not-a-runtime-secret"


def render() -> str:
    """与用例逐字节相同的序列化：排序、中文原样、末尾换行。"""
    os.environ.setdefault("IAM_SESSION_SECRET", DOC_ONLY_SECRET)
    from app.main import create_app

    spec = create_app().openapi()
    spec = json.loads(json.dumps(spec, ensure_ascii=False, sort_keys=True))
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(target: str = "docs/openapi.json") -> str:
    path = pathlib.Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(), encoding="utf-8")
    return str(path)


if __name__ == "__main__":
    out = main(sys.argv[1] if len(sys.argv) > 1 else "docs/openapi.json")
    print(f"openapi written: {out}")
