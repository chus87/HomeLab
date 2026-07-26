#!/usr/bin/env python3
from __future__ import annotations

import argparse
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
RUNTIME_DIRS = {".pytest_cache", "__pycache__", "htmlcov"}
RUNTIME_NAMES = {".coverage", "coverage.xml", "coverage.json"}


def repository_issues(
    root: Path = ROOT,
    *,
    allow_release_artifacts: bool = False,
    ignore_runtime_artifacts: bool = False,
) -> list[str]:
    issues: list[str] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in IGNORED_DIRS for part in relative.parts):
            continue
        if path.is_dir() and path.name in FORBIDDEN_DIRS:
            if ignore_runtime_artifacts and path.name in RUNTIME_DIRS:
                continue
            issues.append(f"directorio generado: {relative.as_posix()}")
            continue
        if not path.is_file():
            continue
        if path.name in FORBIDDEN_NAMES or path.name in RUNTIME_NAMES:
            if ignore_runtime_artifacts and path.name in RUNTIME_NAMES:
                continue
            is_release_artifact = allow_release_artifacts and len(relative.parts) == 1
            if not is_release_artifact:
                issues.append(f"artefacto generado: {relative.as_posix()}")
        elif path.name.startswith(FORBIDDEN_PREFIXES):
            issues.append(f"informe temporal: {relative.as_posix()}")
        elif path.name.endswith(FORBIDDEN_SUFFIXES):
            if not ignore_runtime_artifacts:
                issues.append(f"bytecode generado: {relative.as_posix()}")
        elif relative.parts[:2] == ("tests", "python") and path.name.startswith("test_phase"):
            issues.append(f"prueba con nombre temporal: {relative.as_posix()}")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Comprueba la higiene del árbol fuente")
    parser.add_argument("--allow-release-artifacts", action="store_true")
    parser.add_argument("--ignore-runtime-artifacts", action="store_true")
    args = parser.parse_args()
    allow_release_artifacts = (
        args.allow_release_artifacts
        or os.environ.get("HOMELAB_ALLOW_RELEASE_ARTIFACTS") == "1"
    )
    issues = repository_issues(
        allow_release_artifacts=allow_release_artifacts,
        ignore_runtime_artifacts=args.ignore_runtime_artifacts,
    )
    if issues:
        print("\n".join(f"ERROR: {issue}" for issue in issues), file=sys.stderr)
        return 1
    print("Árbol del repositorio: limpio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
