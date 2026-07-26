from __future__ import annotations

import io
import json
import os
import sys
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.models import (
    AccessDefinition,
    CredentialFieldDefinition,
    CredentialsDefinition,
    InstalledApplication,
)

from homelab.config import default_config
from homelab.context import AppContext
from homelab.db import StateStore
from homelab.errors import BackupError, CommandError, NasUnavailableError
from homelab.operations.backup import ResticBackend, verify_checksums, write_checksums
from homelab.runner import CommandResult, CommandRunner
from homelab.services.credentials import CredentialExporter
from homelab.storage import StorageManager
from tools.safe_restore import validate_tar

ROOT = Path(__file__).resolve().parents[2]


def test_runner_can_use_clean_environment(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TOP_SECRET", "must-not-leak")
    result = CommandRunner().run(
        [sys.executable, "-c", "import os; print(os.environ.get('TOP_SECRET','missing')); print(os.environ['SAFE'])"],
        env={"SAFE": "present", "HOME": str(tmp_path), "PATH": os.environ.get("PATH", "")},
        inherit_environment=False,
    )
    assert result.stdout.splitlines() == ["missing", "present"]


def test_runner_kills_child_process_group(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    script = f"sleep 60 & child=$!; echo $child > {pid_file}; wait"
    with pytest.raises(CommandError):
        CommandRunner().run(["bash", "-c", script], timeout=0.2, terminate_grace=0.1)
    child_pid = int(pid_file.read_text().strip())
    for _ in range(40):
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        stat_path = Path(f"/proc/{child_pid}/stat")
        if stat_path.exists():
            fields = stat_path.read_text(encoding="utf-8").split()
            if len(fields) > 2 and fields[2] == "Z":
                # A zombie has already stopped executing and only awaits collection
                # by its parent/subreaper; it is not an orphaned live command.
                break
        time.sleep(0.05)
    else:
        pytest.fail("El proceso hijo quedó vivo tras el timeout")


def test_running_operation_with_live_owner_is_not_abandoned(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    first = StateStore(path).open()
    operation = first.begin_operation("apply")
    second = StateStore(path).open()
    try:
        row = second.db.execute("SELECT status,owner_pid FROM operations WHERE operation_id=?", (operation,)).fetchone()
        assert row is not None
        assert row["status"] == "running"
        assert row["owner_pid"] == os.getpid()
    finally:
        second.close()
        first.finish_operation(operation, "cancelled")
        first.close()


def test_database_is_migrated_to_hardening_schema(tmp_path: Path) -> None:
    with StateStore(tmp_path / "state.db") as state:
        version = state.db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        columns = {row[1] for row in state.db.execute("PRAGMA table_info(operations)")}
        assert version == 3
        assert {"owner_pid", "boot_id", "hostname", "heartbeat_at", "plan_json", "preconditions_json", "parent_operation_id", "retry_of"} <= columns
        assert state.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='backup_repositories'"
        ).fetchone()


def test_safe_tar_rejects_path_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        info = tarfile.TarInfo("../../etc/passwd")
        payload = b"bad"
        info.size = len(payload)
        handle.addfile(info, io.BytesIO(payload))
    with pytest.raises(SystemExit):
        validate_tar(archive)


def test_checksums_reject_symlinks_and_unlisted_files(tmp_path: Path) -> None:
    root = tmp_path / "backup"
    root.mkdir()
    (root / "data.txt").write_text("ok", encoding="utf-8")
    write_checksums(root)
    (root / "extra.txt").write_text("not listed", encoding="utf-8")
    with pytest.raises(BackupError):
        verify_checksums(root)
    (root / "extra.txt").unlink()
    (root / "link").symlink_to("data.txt")
    with pytest.raises(BackupError):
        write_checksums(root)


class FindmntRunner:
    def __init__(self, mount: Path, available: bool = True) -> None:
        self.mount = mount
        self.available = available

    def run(self, args, **_kwargs):
        command = tuple(str(item) for item in args)
        if command and command[0] == "findmnt":
            output = f"{self.mount} nfs4\n" if self.available else ""
            return CommandResult(command, 0 if self.available else 1, output, "", 0.0)
        return CommandResult(command, 0, "", "", 0.0)


def _nas_storage(tmp_path: Path, available: bool) -> tuple[StorageManager, Path]:
    home = tmp_path / "home"
    mount = tmp_path / "nas"
    nas_root = mount / "dockers"
    nas_root.mkdir(parents=True)
    (nas_root / ".homelab-nas").write_text("homelab\n", encoding="utf-8")
    context = AppContext.build(ROOT)
    config = default_config("tester", home)
    config["local_root"] = str(home / "dockers")
    config["storage"].update(
        {
            "active_backend": "nas",
            "pinned": True,
            "nas_mount": str(mount),
            "nas_root": str(nas_root),
            "backup_root": str(nas_root / "backups"),
        }
    )
    return StorageManager(context, config, FindmntRunner(mount, available)), nas_root / "backups"


def test_backup_destination_requires_real_nas(tmp_path: Path) -> None:
    storage, backup_root = _nas_storage(tmp_path, available=False)
    with pytest.raises(NasUnavailableError):
        storage.validate_backup_root(backup_root)
    assert not backup_root.exists()


def test_backup_destination_accepts_verified_nas(tmp_path: Path) -> None:
    storage, backup_root = _nas_storage(tmp_path, available=True)
    status = storage.validate_backup_root(backup_root)
    assert status and status.filesystem == "nfs4"


class ResticRunner:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []
        self.initialized = False

    def run(self, args, **_kwargs):
        command = tuple(str(item) for item in args)
        self.commands.append(command)
        if command[:3] == ("restic", "cat", "config"):
            if not self.initialized:
                return CommandResult(command, 1, "", "missing", 0.0)
            return CommandResult(command, 0, json.dumps({"id": "repo-123"}), "", 0.0)
        if command[:2] == ("restic", "init"):
            self.initialized = True
            return CommandResult(command, 0, "", "", 0.0)
        return CommandResult(command, 0, "", "", 0.0)


def test_restic_never_initializes_during_normal_check(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("homelab.operations.backup.shutil.which", lambda _name: "/usr/bin/restic")
    password = tmp_path / "restic-password"
    password.write_text("secret\n", encoding="utf-8")
    config = default_config("tester", tmp_path)
    config["backup"].update(
        {"backend": "restic", "restic_repository": "sftp:user@example:/repo", "restic_password_file": str(password)}
    )
    runner = ResticRunner()
    context = AppContext.build(ROOT, dry_run=True)
    storage = StorageManager(context, config, CommandRunner(dry_run=True))
    with StateStore(tmp_path / "state.db") as state:
        backend = ResticBackend(config, runner, state, storage)  # type: ignore[arg-type]
        with pytest.raises(BackupError):
            backend.ensure_exists()
        assert ("restic", "init") not in runner.commands
        assert backend.initialize() == "repo-123"
        assert ("restic", "init") in runner.commands
        recorded = state.backup_repository("sftp:user@example:/repo")
        assert recorded and recorded["repository_id"] == "repo-123"


def test_credentials_are_declarative_for_unknown_module(tmp_path: Path) -> None:
    module = SimpleNamespace(
        order=1,
        name="Nueva aplicación",
        access=AccessDefinition("http", 9999),
        credentials=CredentialsDefinition(
            "generated",
            "Nota del módulo",
            (CredentialFieldDefinition("Clave", "secret", "NEWAPP_KEY"),),
        ),
    )

    class Catalog:
        modules = {"newapp": module}

        def get(self, app_id: str):
            return self.modules[app_id]

    class State:
        def installed_applications(self) -> tuple[InstalledApplication, ...]:
            return (
                InstalledApplication(
                    "newapp", "1.0", True, False, 2, "checksum", {}, (), "now", "now"
                ),
            )

    class Secrets:
        def read(self, _app_id: str):
            return {"NEWAPP_KEY": "declared-value", "DATABASE_PASSWORD": "must-not-appear"}

    config = {
        "admin": {"user": "admin", "email": "admin@example.test"},
        "network": {"server_ip": "192.168.1.20"},
        "apps": {"newapp": {"domain": "", "access": "none"}},
    }
    text = CredentialExporter(tmp_path / "credentials", "tester", config, Catalog(), State(), Secrets()).render()  # type: ignore[arg-type]
    assert "declared-value" in text
    assert "http://192.168.1.20:9999" in text
    assert "must-not-appear" not in text


def test_installed_nas_paths_are_rejected_when_mount_disappears(tmp_path: Path) -> None:
    storage, backup_root = _nas_storage(tmp_path, available=False)
    with pytest.raises(NasUnavailableError):
        storage.validate_installed_paths({"library": str(backup_root.parent / "immich/library")}, require_write=True)


def test_doctor_space_check_does_not_create_backup_directory(tmp_path: Path) -> None:
    from homelab.doctor import Doctor

    doctor = object.__new__(Doctor)
    doctor.findings = []
    missing = tmp_path / "must-not-be-created"
    doctor._space("Espacio de backups", missing, create=False)
    assert not missing.exists()
    assert doctor.findings and doctor.findings[-1].level == "error"


def test_parser_exposes_explicit_restic_initialization() -> None:
    from homelab.cli_parser import build_parser

    args = build_parser().parse_args(["backup", "--init"])
    assert args.command == "backup"
    assert args.backup_init is True
    assert args.app_id is None
