"""导出 OpenAPI 描述到 docs/openapi.json。"""
from __future__ import annotations

import json
import pathlib
import sys

from app.main import create_app


def main(target: str = "docs/openapi.json") -> str:
    spec = create_app().openapi()
    path = pathlib.Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return str(path)


if __name__ == "__main__":
    out = main(sys.argv[1] if len(sys.argv) > 1 else "docs/openapi.json")
    print(f"openapi written: {out}")
