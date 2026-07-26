from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.errors import BackupError, MissingDependencyError
from homelab.models import ResticRepositoryRecord
from homelab.operations import restic_backend as module
from homelab.operations.restic_backend import ResticBackend, ResticSnapshot
from homelab.runner import CommandResult


class Runner:
    def __init__(self, results=()) -> None:
        self.results = list(results)
        self.commands: list[tuple[str, ...]] = []

    def run(self, command, **_kwargs):
        self.commands.append(tuple(command))
        if not self.results:
            return CommandResult(tuple(command), 0, "", "", 0.0)
        result = self.results.pop(0)
        if isinstance(result, CommandResult):
            return result
        return CommandResult(tuple(command), *result, 0.0)


class State:
    def __init__(self, known: ResticRepositoryRecord | None = None) -> None:
        self.known = known
        self.recorded: list[dict[str, str]] = []

    def restic_repository_record(self, _repository: str):
        return self.known

    def record_backup_repository(self, repository: str, **values) -> None:
        self.recorded.append({"repository": repository, **values})


class Storage:
    def __init__(self) -> None:
        self.paths: list[tuple[Path, bool]] = []

    def require_nas_path(self, path: Path, *, require_write: bool):
        self.paths.append((path, require_write))
        return SimpleNamespace(mountpoint=Path("/mnt/nas"), filesystem="ext4")


def config(tmp_path: Path, repository: str | None = None, password: Path | None = None):
    password = password or tmp_path / "restic-password"
    password.write_text("secret\n", encoding="utf-8")
    return {
        "backup": {
            "restic_repository": repository or str(tmp_path / "repository"),
            "restic_password_file": str(password),
        },
        "storage": {"nas_root": str(tmp_path / "nas")},
    }


def result(returncode=0, stdout="", stderr=""):
    return (returncode, stdout, stderr)


def test_snapshot_dto_validates_external_json() -> None:
    snapshot = ResticSnapshot.from_json(
        {"short_id": "abc", "time": "now", "paths": ["/data"], "tags": ["homelab:demo"]}
    )
    assert snapshot.to_mapping() == {
        "id": "abc",
        "time": "now",
        "paths": ["/data"],
        "tags": ["homelab:demo"],
    }
    for invalid in (None, {}, {"id": "abc", "paths": "bad", "tags": []}):
        with pytest.raises(BackupError):
            ResticSnapshot.from_json(invalid)


def test_environment_and_destination_validation(tmp_path: Path, monkeypatch) -> None:
    empty = ResticBackend({"backup": {}, "storage": {}}, Runner(), State(), Storage())
    with pytest.raises(BackupError, match="repository y password_file"):
        empty.environment()

    password = tmp_path / "password"
    password.write_text("secret", encoding="utf-8")
    password.unlink()
    password.symlink_to(tmp_path / "missing")
    backend = ResticBackend(config(tmp_path, password=password), Runner(), State(), Storage())
    with pytest.raises(BackupError, match="no disponible"):
        backend.environment()

    remote = ResticBackend(
        config(tmp_path, repository="sftp:user@example:/repo", password=tmp_path / "remote-pass"),
        Runner(),
        State(),
        Storage(),
    )
    assert remote._local_path() is None
    assert remote._validate_destination(create=False) == ("", "remote")

    local_repo = tmp_path / "nas" / "restic"
    storage = Storage()
    local = ResticBackend(config(tmp_path, repository=f"local:{local_repo}"), Runner(), State(), storage)
    assert local._local_path() == local_repo
    assert local._validate_destination(create=True) == ("/mnt/nas", "ext4")
    assert local_repo.parent.is_dir()
    assert storage.paths == [(local_repo, True)]

    linked = tmp_path / "linked"
    linked.symlink_to(tmp_path / "target")
    backend = ResticBackend(config(tmp_path, repository=str(linked)), Runner(), State(), Storage())
    with pytest.raises(BackupError, match="enlace simbólico"):
        backend._validate_destination(create=False)

    monkeypatch.setattr(module.shutil, "which", lambda _name: None)
    with pytest.raises(MissingDependencyError):
        backend._require_binary()


def test_repository_identity_and_initialization(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ResticBackend, "_require_binary", staticmethod(lambda: None))
    cfg = config(tmp_path)

    for response, message in (
        (result(1), "no existe"),
        (result(0, "not-json"), "configuración inválida"),
        (result(0, "[]"), "configuración inválida"),
        (result(0, "{}"), "identificador"),
    ):
        backend = ResticBackend(cfg, Runner([response]), State(), Storage())
        with pytest.raises(BackupError, match=message):
            backend.repository_id()

    known = ResticRepositoryRecord(cfg["backup"]["restic_repository"], "restic", "other", "", "local", "now", "now")
    backend = ResticBackend(cfg, Runner([result(0, '{"id":"repo-1"}')]), State(known), Storage())
    with pytest.raises(BackupError, match="no coincide"):
        backend.ensure_exists()

    state = State()
    backend = ResticBackend(cfg, Runner([result(0, '{"id":"repo-1"}')]), state, Storage())
    assert backend.ensure_exists() == "repo-1"
    assert state.recorded[-1]["repository_id"] == "repo-1"

    state = State()
    runner = Runner(
        [
            result(1),
            result(0),
            result(0, '{"id":"repo-new"}'),
        ]
    )
    backend = ResticBackend(cfg, runner, state, Storage())
    assert backend.initialize() == "repo-new"
    assert ("restic", "init") in runner.commands
    assert state.recorded[-1]["repository_id"] == "repo-new"


def test_backup_verify_restore_forget_and_snapshot_listing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ResticBackend, "_require_binary", staticmethod(lambda: None))
    cfg = config(tmp_path, repository="sftp:user@example:/repo")

    class ReadyBackend(ResticBackend):
        def ensure_exists(self) -> str:
            return "repo"

    runner = Runner(
        [
            result(0, 'noise\n{"message_type":"summary","snapshot_id":"snap-1"}\n'),
            result(0, '[{"id":"snap-1"}]'),
            result(0),
            result(0),
            result(
                0,
                json.dumps(
                    [
                        {
                            "id": "long-id",
                            "short_id": "short-id",
                            "time": "now",
                            "paths": ["/payload"],
                            "tags": ["homelab:demo"],
                        }
                    ]
                ),
            ),
            result(
                0,
                json.dumps(
                    [
                        {
                            "id": "long-id",
                            "short_id": "short-id",
                            "time": "now",
                            "paths": ["/payload"],
                            "tags": ["homelab:demo"],
                        }
                    ]
                ),
            ),
        ]
    )
    backend = ReadyBackend(cfg, runner, State(), Storage())
    payload = tmp_path / "payload"
    payload.mkdir()
    assert backend.backup("demo", payload, [tmp_path / "external"]) == "snap-1"
    backend.verify_snapshot("snap-1")
    target = tmp_path / "restore"
    assert backend.restore("snap-1", target) == target and target.is_dir()
    backend.forget("demo", 3)
    snapshots = backend.snapshot_models("demo")
    assert snapshots[0].snapshot_id == "short-id"
    assert backend.snapshots("demo")[0]["id"] == "short-id"
    assert runner.commands[0][:2] == ("restic", "backup")
    assert runner.commands[3][1] == "forget"


def test_backup_and_snapshot_error_responses(tmp_path: Path) -> None:
    cfg = config(tmp_path, repository="sftp:user@example:/repo")

    class ReadyBackend(ResticBackend):
        def ensure_exists(self) -> str:
            return "repo"

    payload = tmp_path / "payload"
    payload.mkdir()
    with pytest.raises(BackupError, match="ID del snapshot"):
        ReadyBackend(cfg, Runner([result(0, "{}\ninvalid")]), State(), Storage()).backup(
            "demo", payload, []
        )

    invalid_verifications = (
        (result(1), "verificar"),
        (result(0, "bad-json"), "Respuesta inválida"),
        (result(0, "[]"), "no existe"),
    )
    for response, message in invalid_verifications:
        with pytest.raises(BackupError, match=message):
            ReadyBackend(cfg, Runner([response]), State(), Storage()).verify_snapshot("missing")

    for response in (result(0, "bad-json"), result(0, "{}")):
        with pytest.raises(BackupError, match="lista de snapshots inválida"):
            ReadyBackend(cfg, Runner([response]), State(), Storage()).snapshot_models("demo")
