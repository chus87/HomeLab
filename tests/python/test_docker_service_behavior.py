from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from homelab.errors import DockerError, MissingDependencyError
from homelab.runner import CommandResult
from homelab.services.docker import DockerService, _normalized_repository


class FakeRunner:
    def __init__(self, results: list[CommandResult] | None = None) -> None:
        self.results = list(results or [])
        self.calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(self, args, **kwargs) -> CommandResult:
        command = tuple(str(item) for item in args)
        self.calls.append((command, kwargs))
        if self.results:
            return self.results.pop(0)
        return CommandResult(command, 0, "", "", 0.0)


def _result(code: int = 0, stdout: str = "", stderr: str = "") -> CommandResult:
    return CommandResult((), code, stdout, stderr, 0.0)


def test_repository_normalization_handles_registry_tags_digests_and_library() -> None:
    assert _normalized_repository("ubuntu:24.04") == "library/ubuntu"
    assert _normalized_repository("docker.io/library/ubuntu@sha256:abc") == "library/ubuntu"
    assert _normalized_repository("ghcr.io/Owner/App:v1") == "ghcr.io/owner/app"


def test_command_detects_missing_docker_and_sudo_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("homelab.services.docker.shutil.which", lambda _name: None)
    with pytest.raises(MissingDependencyError):
        DockerService(FakeRunner()).command()  # type: ignore[arg-type]

    monkeypatch.setattr("homelab.services.docker.shutil.which", lambda _name: "/usr/bin/docker")
    assert DockerService(FakeRunner([_result(0)])).command() == ["docker"]  # type: ignore[arg-type]
    assert DockerService(FakeRunner([_result(1)])).command() == ["sudo", "docker"]  # type: ignore[arg-type]


def test_compose_files_running_and_pull_references(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = tmp_path / "app"
    app.mkdir()
    (app / "compose.features.yaml").write_text("services: {}", encoding="utf-8")
    (app / "compose.lock.yaml").write_text("services: {}", encoding="utf-8")
    runner = FakeRunner()
    docker = DockerService(runner)  # type: ignore[arg-type]
    monkeypatch.setattr(docker, "command", lambda: ["docker"])

    assert docker.compose_files(app) == ["-f", "compose.yaml", "-f", "compose.features.yaml", "-f", "compose.lock.yaml"]
    assert docker.compose_files(app, locked=False) == ["-f", "compose.yaml", "-f", "compose.features.yaml"]
    runner.results = [_result(stdout="container-id\n")]
    assert docker.project_running(app)
    docker.pull_references(["one:1", "two:2"])
    assert [call[0][-2:] for call in runner.calls[-2:]] == [("pull", "one:1"), ("pull", "two:2")]


def test_ensure_network_validates_existing_network_or_creates_it(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([_result(stdout='[{"IPAM":{"Config":[{"Subnet":"10.0.0.0/24"}]}}]')])
    docker = DockerService(runner)  # type: ignore[arg-type]
    monkeypatch.setattr(docker, "command", lambda: ["docker"])
    docker.ensure_network("homelab", "10.0.0.0/24")

    runner.results = [_result(stdout='[{"IPAM":{"Config":[{"Subnet":"10.1.0.0/24"}]}}]')]
    with pytest.raises(DockerError, match="se esperaba"):
        docker.ensure_network("homelab", "10.0.0.0/24")

    runner.results = [_result(stdout="not-json")]
    with pytest.raises(DockerError, match="inspección inválida"):
        docker.ensure_network("homelab", "10.0.0.0/24")

    runner.results = [_result(code=1), _result()]
    docker.ensure_network("homelab", "10.0.0.0/24")
    assert runner.calls[-1][0][-6:] == ("network", "create", "--driver", "bridge", "--subnet", "10.0.0.0/24", "homelab")[-6:]


def test_image_record_selects_digest_for_requested_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([
        _result(stdout='["docker.io/library/other@sha256:o","docker.io/library/demo@sha256:d"]|sha256:id\n'),
        _result(code=1),
        _result(stdout='not-json|sha256:id2'),
    ])
    docker = DockerService(runner)  # type: ignore[arg-type]
    monkeypatch.setattr(docker, "command", lambda: ["docker"])

    matched = docker.image_record_model("demo:1")
    missing = docker.image_record_model("missing:1")
    malformed = docker.image_record_model("demo:2")

    assert matched.resolved == "docker.io/library/demo@sha256:d"
    assert matched.image_id == "sha256:id"
    assert missing.resolved == "missing:1" and missing.image_id == ""
    assert malformed.resolved == "demo:2"
    assert docker.image_record("demo:3")["reference"] == "demo:3"


def test_write_image_lock_validates_compose_json_and_persists_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = tmp_path / "app"
    app.mkdir()
    docker = DockerService(FakeRunner())  # type: ignore[arg-type]
    monkeypatch.setattr(
        docker,
        "compose_unlocked",
        lambda *_args, **_kwargs: _result(stdout=json.dumps({"services": {"web": {"image": "demo:1"}, "build": {}}})),
    )
    monkeypatch.setattr(
        docker,
        "image_record_model",
        lambda reference: __import__("homelab.models.docker", fromlist=["DockerImageRecord"]).DockerImageRecord(
            reference, "demo@sha256:x", "sha256:x"
        ),
    )

    records = docker.write_image_lock(app)

    assert records[0]["service"] == "web"
    assert yaml.safe_load((app / "compose.lock.yaml").read_text(encoding="utf-8")) == {
        "services": {"web": {"image": "demo@sha256:x"}}
    }
    assert oct((app / "compose.lock.yaml").stat().st_mode & 0o777) == "0o644"

    monkeypatch.setattr(docker, "compose_unlocked", lambda *_args, **_kwargs: _result(stdout="{"))
    with pytest.raises(DockerError, match="JSON inválida"):
        docker.write_image_lock(app)
    monkeypatch.setattr(docker, "compose_unlocked", lambda *_args, **_kwargs: _result(stdout="[]"))
    with pytest.raises(DockerError, match="services"):
        docker.write_image_lock(app)
    monkeypatch.setattr(docker, "compose_unlocked", lambda *_args, **_kwargs: _result(stdout='{"services":{"bad":[]}}'))
    with pytest.raises(DockerError, match="Servicio Compose inválido"):
        docker.write_image_lock(app)


def test_container_states_validate_inspect_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = FakeRunner([_result(stdout="id1 id2"), _result(stdout="/web|running|healthy"), _result(code=1)])
    docker = DockerService(runner)  # type: ignore[arg-type]
    monkeypatch.setattr(docker, "command", lambda: ["docker"])
    states = docker.container_state_models(tmp_path)
    assert len(states) == 1 and states[0].name == "web"
    assert docker.container_states(tmp_path) == []

    runner.results = [_result(stdout="id3"), _result(stdout="broken")]
    with pytest.raises(DockerError, match="estado inválido"):
        docker.container_state_models(tmp_path)
