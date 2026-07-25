from __future__ import annotations

import os
from pathlib import Path

from tools.check_repository import repository_issues

ROOT = Path(__file__).resolve().parents[2]


def test_repository_tree_contains_no_generated_or_temporary_artifacts() -> None:
    allow_release_artifacts = os.environ.get("HOMELAB_ALLOW_RELEASE_ARTIFACTS") == "1"
    assert repository_issues(
        ROOT, allow_release_artifacts=allow_release_artifacts
    ) == []


def test_repository_checker_detects_reports_caches_and_bytecode(tmp_path: Path) -> None:
    (tmp_path / "CAMBIOS_FASE_9.md").write_text("temporal", encoding="utf-8")
    (tmp_path / ".pytest_cache").mkdir()
    (tmp_path / "module.pyc").write_bytes(b"bytecode")

    issues = repository_issues(tmp_path)

    assert any("informe temporal" in issue for issue in issues)
    assert any("directorio generado" in issue for issue in issues)
    assert any("bytecode generado" in issue for issue in issues)


def test_repository_checker_allows_only_root_release_artifacts(tmp_path: Path) -> None:
    (tmp_path / "SBOM.cdx.json").write_text("{}", encoding="utf-8")
    nested = tmp_path / "docs"
    nested.mkdir()
    (nested / "SBOM.spdx.json").write_text("{}", encoding="utf-8")

    issues = repository_issues(tmp_path, allow_release_artifacts=True)

    assert not any(issue.endswith("SBOM.cdx.json") for issue in issues)
    assert any(issue.endswith("docs/SBOM.spdx.json") for issue in issues)
