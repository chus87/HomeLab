#!/usr/bin/env python3
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
USES_RE = re.compile(r"^(?P<indent>\s*)-?\s*uses:\s*(?P<action>[^\s#]+)(?:\s+#\s*(?P<version>v\d+\.\d+\.\d+))?\s*$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def main() -> int:
    errors: list[str] = []
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
    for workflow in workflows:
        for line_number, line in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
            match = USES_RE.match(line)
            if not match:
                continue
            action = match.group("action")
            if action.startswith("./") or action.startswith("docker://"):
                continue
            if "@" not in action:
                errors.append(f"{workflow.relative_to(ROOT)}:{line_number}: acción sin revisión")
                continue
            _, revision = action.rsplit("@", 1)
            if not SHA_RE.fullmatch(revision):
                errors.append(f"{workflow.relative_to(ROOT)}:{line_number}: acción no fijada por SHA completo")
            if not match.group("version"):
                errors.append(f"{workflow.relative_to(ROOT)}:{line_number}: falta comentario de versión")
    if errors:
        print("\n".join(f"ERROR: {error}" for error in errors), file=sys.stderr)
        return 1
    print(f"GitHub Actions fijadas por SHA: {len(workflows)} workflows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
