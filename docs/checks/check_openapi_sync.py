"""CI guard: the exported OpenAPI must be byte-identical to docs/openapi.json.

不依赖 git（容器内 job 的 git 可用性/属主检查会干扰 diff），直接比较运行期渲染结果与仓库内文件。
"""
from __future__ import annotations

import difflib
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.scripts.export_openapi import render  # noqa: E402


def main() -> int:
    target = ROOT / "docs" / "openapi.json"
    committed = target.read_text(encoding="utf-8")
    fresh = render()
    if committed == fresh:
        print("openapi in sync: %d bytes" % len(fresh.encode("utf-8")))
        return 0
    print("openapi drift detected", file=sys.stderr)
    diff = difflib.unified_diff(
        committed.splitlines(), fresh.splitlines(), "committed", "runtime", lineterm="", n=2
    )
    for line in list(diff)[:40]:
        print(line, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())