from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tools.generate_provenance import generate_provenance
from tools.supply_chain import docker_components, load_all_locks, parse_lock

ROOT = Path(__file__).resolve().parents[2]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_runtime_and_dev_locks_are_complete_and_hashed() -> None:
    runtime, dev = load_all_locks(ROOT)
    assert len(runtime) == 18
    assert len(dev) == 5
    assert all(item.hashes for item in runtime + dev)
    assert {item.normalized_name for item in runtime} >= {
        "httpx",
        "jsonschema",
        "pyyaml",
        "rich",
        "typing-extensions",
    }
    assert {item.normalized_name for item in dev} == {
        "coverage",
        "iniconfig",
        "pluggy",
        "pytest",
        "pytest-cov",
    }


def test_lock_parser_rejects_unpinned_or_unhashed_dependencies(tmp_path: Path) -> None:
    unpinned = tmp_path / "unpinned.lock"
    unpinned.write_text("demo>=1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no fijada"):
        parse_lock(unpinned)
    unhashed = tmp_path / "unhashed.lock"
    unhashed.write_text("demo==1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="sin hash"):
        parse_lock(unhashed)


def test_dependency_lock_verifier_passes() -> None:
    result = subprocess.run(
        [sys.executable, "tools/verify_dependency_lock.py"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Locks verificados" in result.stdout


def test_bootstrap_and_runtime_enforce_hashes_and_binary_wheels() -> None:
    bootstrap = (ROOT / "bootstrap.sh").read_text(encoding="utf-8")
    runtime = (ROOT / "src/homelab/self_runtime.py").read_text(encoding="utf-8")
    for content in (bootstrap, runtime):
        assert "--require-hashes" in content
        assert "--only-binary=:all:" in content
        assert "--no-deps" in content


def test_all_external_actions_are_pinned_by_full_sha() -> None:
    uses = []
    for workflow in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
        uses.extend(re.findall(r"uses:\s*([^\s#]+)(?:\s+#\s*(v\d+\.\d+\.\d+))?", workflow.read_text()))
    assert uses
    for action, version in uses:
        if action.startswith("./") or action.startswith("docker://"):
            continue
        revision = action.rsplit("@", 1)[1]
        assert re.fullmatch(r"[0-9a-f]{40}", revision)
        assert version


def test_sboms_are_deterministic_and_cover_python_and_containers(tmp_path: Path) -> None:
    output = tmp_path / "sbom"
    command = [sys.executable, "tools/generate_sbom.py", "--output-dir", str(output)]
    subprocess.run(command, cwd=ROOT, check=True)
    first = (digest(output / "SBOM.cdx.json"), digest(output / "SBOM.spdx.json"))
    subprocess.run(command, cwd=ROOT, check=True)
    second = (digest(output / "SBOM.cdx.json"), digest(output / "SBOM.spdx.json"))
    assert first == second

    cdx = json.loads((output / "SBOM.cdx.json").read_text(encoding="utf-8"))
    names = {component["name"] for component in cdx["components"]}
    assert "httpx" in names
    assert "pytest" in names
    for item in docker_components(ROOT):
        assert item["reference"] in names


def test_spdx_sbom_describes_current_release(tmp_path: Path) -> None:
    output = tmp_path / "sbom"
    subprocess.run(
        [sys.executable, "tools/generate_sbom.py", "--output-dir", str(output)],
        cwd=ROOT,
        check=True,
    )
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    spdx = json.loads((output / "SBOM.spdx.json").read_text(encoding="utf-8"))
    assert spdx["spdxVersion"] == "SPDX-2.3"
    assert spdx["name"] == f"homelab-installer-{version}"
    assert any(package["name"] == "homelab-installer" for package in spdx["packages"])
    assert any(relation["relationshipType"] == "DEPENDS_ON" for relation in spdx["relationships"])


def test_ci_covers_supported_python_versions_and_security_scanners() -> None:
    validate = (ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
    for version in ('"3.11"', '"3.12"', '"3.13"'):
        assert version in validate
    security = (ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8")
    assert "gh-action-pip-audit" in security
    assert "gitleaks-action" in security
    assert "trivy-action" in security
    assert "require-hashes: true" in security
    assert (ROOT / ".github/workflows/codeql.yml").is_file()


def test_release_workflow_requires_tag_version_and_attests_artifacts() -> None:
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert 'tags:' in workflow
    assert '"v*"' in workflow
    assert "attest-build-provenance" in workflow
    assert "test \"${GITHUB_REF_NAME#v}\" = \"$(cat VERSION)\"" in workflow
    assert "gh release create" in workflow


def test_makefile_exposes_supply_chain_targets() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    for target in ("verify-locks:", "sbom:", "supply-chain:"):
        assert target in makefile
    assert "tools/verify_supply_chain.py" in makefile


def test_provenance_generator_is_deterministic_and_covers_release_artifacts(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "homelab-installer-5.0.0.zip").write_bytes(b"zip")
    (dist / "SBOM.cdx.json").write_text("{}\n", encoding="utf-8")
    first = generate_provenance(root=ROOT, dist=dist)
    first_digest = digest(first)
    second = generate_provenance(root=ROOT, dist=dist)
    assert digest(second) == first_digest
    data = json.loads(second.read_text(encoding="utf-8"))
    assert data["_type"] == "https://in-toto.io/Statement/v1"
    assert data["predicateType"] == "https://slsa.dev/provenance/v1"
    assert {item["name"] for item in data["subject"]} == {
        "homelab-installer-5.0.0.zip",
        "SBOM.cdx.json",
    }
    assert data["predicate"]["buildDefinition"]["internalParameters"]["locks"]
