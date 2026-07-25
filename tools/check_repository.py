#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IGNORED_DIRS = {".git", "dist"}
FORBIDDEN_DIRS = {
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "build",
    "htmlcov",
    "venv",
}
FORBIDDEN_NAMES = {
    ".coverage",
    "coverage.xml",
    "RELEASE-MANIFEST.json",
    "SBOM.cdx.json",
    "SBOM.spdx.json",
    "SHA256SUMS.txt",
}
FORBIDDEN_PREFIXES = ("CAMBIOS_FASE_", "VALIDACION_FASE_")
FORBIDDEN_SUFFIXES = (".pyc", ".pyo")


def repository_issues(
    root: Path = ROOT, *, allow_release_artifacts: bool = False
) -> list[str]:
    issues: list[str] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in IGNORED_DIRS for part in relative.parts):
            continue
        if path.is_dir() and path.name in FORBIDDEN_DIRS:
            issues.append(f"directorio generado: {relative.as_posix()}")
            continue
        if not path.is_file():
            continue
        if path.name in FORBIDDEN_NAMES:
            is_release_artifact = allow_release_artifacts and len(relative.parts) == 1
            if not is_release_artifact:
                issues.append(f"artefacto generado: {relative.as_posix()}")
        elif path.name.startswith(FORBIDDEN_PREFIXES):
            issues.append(f"informe temporal: {relative.as_posix()}")
        elif path.name.endswith(FORBIDDEN_SUFFIXES):
            issues.append(f"bytecode generado: {relative.as_posix()}")
        elif relative.parts[:2] == ("tests", "python") and path.name.startswith("test_phase"):
            issues.append(f"prueba con nombre temporal: {relative.as_posix()}")
    return issues


def main() -> int:
    allow_release_artifacts = os.environ.get("HOMELAB_ALLOW_RELEASE_ARTIFACTS") == "1"
    issues = repository_issues(allow_release_artifacts=allow_release_artifacts)
    if issues:
        print("\n".join(f"ERROR: {issue}" for issue in issues), file=sys.stderr)
        return 1
    print("Árbol del repositorio: limpio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
