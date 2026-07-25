#!/usr/bin/env python3
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
EXTERNAL_PREFIXES = ("http://", "https://", "mailto:", "sandbox:")


def markdown_files() -> list[Path]:
    return [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]


def local_targets(path: Path) -> list[str]:
    targets: list[str] = []
    for raw_target in LINK_RE.findall(path.read_text(encoding="utf-8")):
        target = raw_target.strip().split("#", 1)[0]
        if target and not target.startswith(EXTERNAL_PREFIXES):
            targets.append(target)
    return targets


def validate_links() -> list[str]:
    errors: list[str] = []
    repository_root = ROOT.resolve()
    for path in markdown_files():
        for target in local_targets(path):
            resolved = (path.parent / target).resolve()
            if resolved != repository_root and repository_root not in resolved.parents:
                errors.append(
                    f"{path.relative_to(ROOT)}: enlace fuera del repositorio: {target}"
                )
            elif not resolved.exists():
                errors.append(
                    f"{path.relative_to(ROOT)}: enlace inexistente: {target}"
                )
    return errors


def main() -> int:
    errors = validate_links()
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Enlaces locales de documentación: correctos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
