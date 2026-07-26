from __future__ import annotations

from pathlib import Path

from tools.check_repository import repository_issues


def test_repository_checker_accepts_a_clean_source_tree(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Proyecto\n", encoding="utf-8")

    assert repository_issues(tmp_path) == []


def test_repository_checker_detects_reports_caches_coverage_and_bytecode(tmp_path: Path) -> None:
    (tmp_path / "CAMBIOS_FASE_9.md").write_text("temporal", encoding="utf-8")
    (tmp_path / ".pytest_cache").mkdir()
    (tmp_path / "module.pyc").write_bytes(b"bytecode")
    (tmp_path / ".coverage").write_text("datos", encoding="utf-8")
    (tmp_path / "coverage.xml").write_text("<coverage />", encoding="utf-8")

    issues = repository_issues(tmp_path)

    assert any("informe temporal" in issue for issue in issues)
    assert any("directorio generado" in issue for issue in issues)
    assert any("bytecode generado" in issue for issue in issues)
    assert any(issue.endswith(".coverage") for issue in issues)
    assert any(issue.endswith("coverage.xml") for issue in issues)


def test_repository_checker_can_ignore_runtime_test_and_coverage_artifacts(tmp_path: Path) -> None:
    (tmp_path / ".pytest_cache").mkdir()
    cache = tmp_path / "src" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "module.pyc").write_bytes(b"bytecode")
    (tmp_path / "coverage.xml").write_text("<coverage />", encoding="utf-8")

    issues = repository_issues(tmp_path, ignore_runtime_artifacts=True)

    assert not any(".pytest_cache" in issue for issue in issues)
    assert not any("__pycache__" in issue or ".pyc" in issue for issue in issues)
    assert not any(issue.endswith("coverage.xml") for issue in issues)


def test_repository_checker_allows_only_root_release_artifacts(tmp_path: Path) -> None:
    (tmp_path / "SBOM.cdx.json").write_text("{}", encoding="utf-8")
    nested = tmp_path / "docs"
    nested.mkdir()
    (nested / "SBOM.spdx.json").write_text("{}", encoding="utf-8")

    issues = repository_issues(tmp_path, allow_release_artifacts=True)

    assert not any(issue.endswith("SBOM.cdx.json") for issue in issues)
    assert any(issue.endswith("docs/SBOM.spdx.json") for issue in issues)
