from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from homelab.config import ConfigStore, default_config
from homelab.context import AppContext
from homelab.db import StateStore
from homelab.errors import BackupError, CommandError, NasUnavailableError, RestoreError, RollbackError
from homelab.integrations.http import HttpClient
from homelab.logging import configure_logging, redact
from homelab.models import (
    ApplicationPlan,
    BackupDefinition,
    InstalledApplication,
    RestoreDefinition,
)
from homelab.operations.apply import ApplicationExecutor
from homelab.operations.backup import BackupManager, write_checksums
from homelab.operations.restore import RestoreManager
from homelab.runner import CommandResult, CommandRunner
from homelab.storage import MIN_BACKUP_FREE_BYTES, StorageManager
from homelab.systemd import SystemdInstaller, _systemd_quote
from homelab.versions import VersionLockStore

ROOT = Path(__file__).resolve().parents[2]


class MemoryState:
    def __init__(self, app_id: str, version: str, storage_paths: dict[str, str]) -> None:
        self.installed = InstalledApplication(
            app_id=app_id,
            version=version,
            enabled=True,
            uses_nas=False,
            module_schema=1,
            module_checksum="test-checksum",
            storage_paths=deepcopy(storage_paths),
            image_lock=(),
            installed_at=None,
            updated_at=None,
        )
        self.backups: list[dict[str, Any]] = []
        self.restores: list[dict[str, Any]] = []

    def installed_application(self, app_id: str) -> InstalledApplication | None:
        return self.installed if app_id == self.installed.app_id else None

    def record_backup(
        self,
        backup_id: str,
        app_id: str,
        backend: str,
        path: str,
        version: str,
        consistency: str,
        status: str,
        manifest: dict[str, Any],
        verified: bool = False,
    ) -> None:
        self.backups.append(
            {
                "backup_id": backup_id,
                "app_id": app_id,
                "backend": backend,
                "path": path,
                "version": version,
                "consistency": consistency,
                "status": status,
                "manifest": deepcopy(manifest),
                "verified": verified,
            }
        )

    def begin_restore(self, app_id: str, source: str, safety_backup_id: str | None = None) -> str:
        restore_id = f"restore-{len(self.restores) + 1}"
        self.restores.append(
            {
                "restore_id": restore_id,
                "app_id": app_id,
                "source": source,
                "safety_backup_id": safety_backup_id,
                "status": "running",
            }
        )
        return restore_id

    def finish_restore(
        self,
        restore_id: str,
        status: str,
        detail: str = "",
        rollback_status: str | None = None,
    ) -> None:
        item = next(entry for entry in self.restores if entry["restore_id"] == restore_id)
        item.update(status=status, detail=detail, rollback_status=rollback_status)

    def restic_repository_record(self, _repository: str) -> None:
        return None

    def record_backup_repository(self, *_args: object, **_kwargs: object) -> None:
        pass


class FakeCatalog:
    def __init__(self, module: Any) -> None:
        self.module = module

    def get(self, app_id: str) -> Any:
        if app_id != self.module.id:
            raise KeyError(app_id)
        return self.module


class StatefulHooks:
    def __init__(self, storage_file: Path) -> None:
        self.storage_file = storage_file
        self.fail_backup = False
        self.fail_restore_reasons: set[str] = set()
        self.fail_all_restores = False
        self.restore_calls: list[str] = []

    def run(self, _app_id: str, hook: str, **kwargs) -> None:
        if hook == "backup":
            payload = Path(kwargs["backup_tmp"])
            destination = payload / "data" / self.storage_file.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.storage_file, destination)
            if self.fail_backup:
                raise RuntimeError("fallo de backup inyectado")
            return
        if hook == "restore":
            source = Path(kwargs["restore_source"])
            manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
            reason = str(manifest.get("reason", ""))
            self.restore_calls.append(reason)
            shutil.copy2(source / "data" / self.storage_file.name, self.storage_file)
            if self.fail_all_restores or reason in self.fail_restore_reasons:
                raise RuntimeError(f"fallo de restore inyectado: {reason}")


class NoopHealth:
    def wait(self, *_args, **_kwargs) -> None:
        pass


class FailingHealth:
    def wait(self, *_args, **_kwargs) -> None:
        raise RuntimeError("healthcheck inyectado")


class NoopDocker:
    pass


def build_backup_stack(
    tmp_path: Path, monkeypatch
) -> tuple[BackupManager, RestoreManager, MemoryState, StatefulHooks, Path]:
    xdg = tmp_path / "xdg con espacios"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg / "cache"))
    context = AppContext.build(ROOT)
    context.paths.prepare()

    local_root = tmp_path / "dockers"
    app_id = "test-app"
    app_dir = local_root / app_id
    storage_dir = app_dir / "data" / "content"
    storage_dir.mkdir(parents=True)
    storage_file = storage_dir / "value.txt"
    storage_file.write_text("original", encoding="utf-8")
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "compose.yaml").write_text("name: test-app\nservices: {}\n", encoding="utf-8")
    (app_dir / ".env").write_text("PASSWORD=not-a-real-secret\n", encoding="utf-8")

    module_dir = tmp_path / "module"
    module_dir.mkdir()
    (module_dir / "app.json").write_text('{"id":"test-app"}\n', encoding="utf-8")
    (module_dir / "versions.json").write_text('{"recommended":"1.0"}\n', encoding="utf-8")
    module = SimpleNamespace(
        id=app_id,
        module_dir=module_dir,
        checksum="module-checksum",
        backup=BackupDefinition(True, "quiesced"),
        restore=RestoreDefinition(True, ""),
    )
    catalog = FakeCatalog(module)
    config = default_config(context.paths.user, context.paths.home)
    config["local_root"] = str(local_root)
    config["storage"].update(
        {
            "mode": "local",
            "active_backend": "local",
            "pinned": True,
            "backup_root": str(local_root / "backups"),
        }
    )
    config["backup"]["backend"] = "filesystem"
    config["schedules"]["retention"] = 10
    config["network"]["server_ip"] = "192.0.2.10"
    storage_paths = {"content": str(storage_dir)}
    state = MemoryState(app_id, "1.0", storage_paths)
    hooks = StatefulHooks(storage_file)
    storage = StorageManager(context, config, CommandRunner())
    backup = BackupManager(
        context,
        config,
        catalog,  # type: ignore[arg-type]
        state,  # type: ignore[arg-type]
        hooks,  # type: ignore[arg-type]
        NoopDocker(),  # type: ignore[arg-type]
        CommandRunner(),
        storage,
    )
    restore = RestoreManager(
        context,
        config,
        catalog,  # type: ignore[arg-type]
        state,  # type: ignore[arg-type]
        backup,
        hooks,  # type: ignore[arg-type]
        NoopHealth(),  # type: ignore[arg-type]
        NoopDocker(),  # type: ignore[arg-type]
        storage,
    )
    return backup, restore, state, hooks, storage_file


def test_filesystem_backup_is_verifiable_and_tampering_is_detected(tmp_path: Path, monkeypatch) -> None:
    backup, _restore, state, _hooks, _storage_file = build_backup_stack(tmp_path, monkeypatch)

    result = backup.create("test-app")
    payload = Path(result["path"])

    assert backup.verify(payload)["reason"] == "manual"
    assert state.backups[-1]["status"] == "succeeded"
    assert state.backups[-1]["verified"] is True
    (payload / "data" / "value.txt").write_text("manipulado", encoding="utf-8")
    with pytest.raises(BackupError, match="Checksum incorrecto"):
        backup.verify(payload)


def test_failed_backup_removes_partial_directory_and_records_failure(tmp_path: Path, monkeypatch) -> None:
    backup, _restore, state, hooks, _storage_file = build_backup_stack(tmp_path, monkeypatch)
    hooks.fail_backup = True

    with pytest.raises(RuntimeError, match="fallo de backup inyectado"):
        backup.create("test-app")

    app_backup_root = backup.backup_root() / "test-app"
    assert not list(app_backup_root.glob(".*.partial-*"))
    assert state.backups[-1]["status"] == "failed"
    assert state.backups[-1]["verified"] is False


def test_restore_success_uses_real_backup_payload(tmp_path: Path, monkeypatch) -> None:
    backup, restore, state, hooks, storage_file = build_backup_stack(tmp_path, monkeypatch)
    source = backup.create("test-app", reason="manual", retention=False)["path"]
    storage_file.write_text("valor posterior", encoding="utf-8")

    restore.restore("test-app", source)

    assert storage_file.read_text(encoding="utf-8") == "original"
    assert hooks.restore_calls == ["manual"]
    assert state.restores[-1]["status"] == "succeeded"
    assert state.restores[-1]["safety_backup_id"]


def test_restore_failure_rolls_back_to_safety_backup(tmp_path: Path, monkeypatch) -> None:
    backup, restore, state, hooks, storage_file = build_backup_stack(tmp_path, monkeypatch)
    source = backup.create("test-app", reason="manual", retention=False)["path"]
    storage_file.write_text("estado antes del restore", encoding="utf-8")
    hooks.fail_restore_reasons.add("manual")

    with pytest.raises(RestoreError, match="Falló la restauración"):
        restore.restore("test-app", source)

    assert storage_file.read_text(encoding="utf-8") == "estado antes del restore"
    assert hooks.restore_calls == ["manual", "pre-restore"]
    assert state.restores[-1]["status"] == "failed"
    assert state.restores[-1]["rollback_status"] == "succeeded"


def test_restore_and_rollback_failure_is_recorded(tmp_path: Path, monkeypatch) -> None:
    backup, restore, state, hooks, storage_file = build_backup_stack(tmp_path, monkeypatch)
    source = backup.create("test-app", reason="manual", retention=False)["path"]
    storage_file.write_text("estado vivo", encoding="utf-8")
    hooks.fail_all_restores = True

    with pytest.raises(RollbackError, match="también el rollback"):
        restore.restore("test-app", source)

    assert state.restores[-1]["status"] == "failed"
    assert state.restores[-1]["rollback_status"] == "failed"


def test_verify_only_does_not_modify_data_or_create_safety_backup(tmp_path: Path, monkeypatch) -> None:
    backup, restore, state, hooks, storage_file = build_backup_stack(tmp_path, monkeypatch)
    source = backup.create("test-app", reason="manual", retention=False)["path"]
    storage_file.write_text("sin cambios", encoding="utf-8")
    backup_count = len(state.backups)

    restore.restore("test-app", source, verify_only=True)

    assert storage_file.read_text(encoding="utf-8") == "sin cambios"
    assert len(state.backups) == backup_count
    assert hooks.restore_calls == []
    assert state.restores == []


def test_healthcheck_failure_after_restore_also_triggers_rollback(tmp_path: Path, monkeypatch) -> None:
    backup, restore, state, hooks, storage_file = build_backup_stack(tmp_path, monkeypatch)
    source = backup.create("test-app", reason="manual", retention=False)["path"]
    storage_file.write_text("estado estable", encoding="utf-8")
    restore.health = FailingHealth()  # type: ignore[assignment]

    with pytest.raises(RollbackError, match="también el rollback"):
        restore.restore("test-app", source)

    # El hook de rollback se ejecutó y recuperó los datos, aunque el healthcheck simulado volvió a fallar.
    assert storage_file.read_text(encoding="utf-8") == "estado estable"
    assert state.restores[-1]["rollback_status"] == "failed"


def _make_retention_backup(root: Path, name: str, created_at: datetime) -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "manifest.json").write_text(
        json.dumps({"backup_id": name, "created_at": created_at.isoformat(), "application": "test-app"}),
        encoding="utf-8",
    )
    write_checksums(path)
    return path


def test_retention_deletes_only_old_managed_backups(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    now = datetime.now(timezone.utc)
    names = [
        "2026-07-25_10-00-00-aaaaaaaa",
        "2026-07-25_10-00-00-bbbbbbbb",
        "2026-07-25_10-00-00-cccccccc",
    ]
    managed = [_make_retention_backup(root, name, now + timedelta(seconds=index)) for index, name in enumerate(names)]
    unrelated = root / "documentos-personales"
    unrelated.mkdir()
    (unrelated / "no-borrar.txt").write_text("dato", encoding="utf-8")
    external = tmp_path / "external"
    external.mkdir()
    link = root / "2026-07-25_10-00-00-dddddddd"
    link.symlink_to(external, target_is_directory=True)

    BackupManager._filesystem_retention(root, 2)

    assert not managed[0].exists()
    assert managed[1].exists() and managed[2].exists()
    assert unrelated.exists()
    assert link.is_symlink() and external.exists()


def test_retention_accepts_legacy_naive_timestamps(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    legacy = _make_retention_backup(
        root,
        "2026-07-25_10-00-00-11111111",
        datetime(2026, 7, 25, 10, 0),
    )
    current = _make_retention_backup(
        root,
        "2026-07-25_10-00-00-22222222",
        datetime(2026, 7, 25, 11, 0, tzinfo=timezone.utc),
    )

    BackupManager._filesystem_retention(root, 1)

    assert not legacy.exists()
    assert current.exists()


def test_retention_uses_manifest_time_not_random_suffix(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    newer = _make_retention_backup(
        root,
        "2026-07-25_10-00-00-00000000",
        datetime(2026, 7, 25, 12, 0, tzinfo=timezone.utc),
    )
    older = _make_retention_backup(
        root,
        "2026-07-25_10-00-00-ffffffff",
        datetime(2026, 7, 25, 11, 0, tzinfo=timezone.utc),
    )

    BackupManager._filesystem_retention(root, 1)

    assert newer.exists()
    assert not older.exists()


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("PASSWORD=super-secret", "super-secret"),
        ('{"access_token":"abc.def"}', "abc.def"),
        ("https://example.test/?token=query-secret&x=1", "query-secret"),
        ("Authorization: Bearer header-secret", "header-secret"),
        ("Authorization=Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("api_key: api-secret", "api-secret"),
    ],
)
def test_redact_covers_common_secret_formats(raw: str, secret: str) -> None:
    sanitized = redact(raw)
    assert secret not in sanitized
    assert "<redacted>" in sanitized


def test_logging_redacts_stream_json_and_exception(tmp_path: Path, capsys) -> None:
    logger = configure_logging(tmp_path, verbose=True)
    try:
        try:
            raise RuntimeError("password=exception-secret")
        except RuntimeError:
            logger.exception("token=message-secret Authorization: Bearer bearer-secret")
        for handler in logger.handlers:
            handler.flush()
    finally:
        for handler in logger.handlers:
            handler.close()

    stderr = capsys.readouterr().err
    jsonl = (tmp_path / "homelab.jsonl").read_text(encoding="utf-8")
    for secret in ("exception-secret", "message-secret", "bearer-secret"):
        assert secret not in stderr
        assert secret not in jsonl
    record = json.loads(jsonl.splitlines()[-1])
    assert "<redacted>" in record["message"]
    assert "<redacted>" in record["exception"]
    assert (tmp_path / "homelab.jsonl").stat().st_mode & 0o777 == 0o600


def test_http_errors_redact_query_and_response_secrets() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            text='{"password":"body-secret","access_token":"response-token"}',
        )

    client = HttpClient(base_url="https://example.test", timeout=1)
    client.client.close()
    client.client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://example.test")
    try:
        with pytest.raises(CommandError) as caught:
            client.request("GET", "/api?token=query-secret", retries=0)
    finally:
        client.close()

    message = str(caught.value)
    assert "query-secret" not in message
    assert "body-secret" not in message
    assert "response-token" not in message
    assert message.count("<redacted>") >= 3


def test_command_runner_redacts_explicit_secret_from_command_and_error() -> None:
    logger = logging.getLogger("resilience-runner")
    output: list[str] = []

    class ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            output.append(record.getMessage())

    handler = ListHandler()
    logger.handlers[:] = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    runner = CommandRunner(logger=logger)
    secret = "literal-command-secret"

    with pytest.raises(CommandError) as caught:
        runner.run(
            ["bash", "-c", 'printf "%s" "$1" >&2; exit 7', "bash", secret],
            secret_values=[secret],
        )

    assert secret not in "\n".join(output)
    assert secret not in str(caught.value)


class NasRunner:
    def __init__(self, mount: Path, filesystem: str = "nfs4") -> None:
        self.mount = mount
        self.filesystem = filesystem

    def run(self, args, **_kwargs) -> CommandResult:
        command = tuple(str(item) for item in args)
        if "-T" in command:
            return CommandResult(command, 0, f"{self.mount} {self.filesystem}\n", "", 0.0)
        return CommandResult(command, 0, f"{self.mount} {self.filesystem}\n", "", 0.0)


def build_nas_storage(tmp_path: Path, monkeypatch) -> tuple[StorageManager, Path, Path]:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / ".cache"))
    context = AppContext.build(ROOT)
    mount = tmp_path / "nas"
    nas_root = mount / "dockers"
    nas_root.mkdir(parents=True)
    config = default_config(context.paths.user, context.paths.home)
    config["local_root"] = str(tmp_path / "local")
    config["storage"].update(
        {
            "mode": "hybrid",
            "active_backend": "nas",
            "pinned": True,
            "nas_mount": str(mount),
            "nas_root": str(nas_root),
            "backup_root": str(nas_root / "backups"),
        }
    )
    return StorageManager(context, config, NasRunner(mount)), mount, nas_root  # type: ignore[arg-type]


def test_nas_status_rejects_missing_wrong_type_and_symlink_sentinel(tmp_path: Path, monkeypatch) -> None:
    storage, _mount, nas_root = build_nas_storage(tmp_path, monkeypatch)
    assert storage.nas_status().available is False
    sentinel = nas_root / ".homelab-nas"
    directory_target = tmp_path / "sentinel-target"
    directory_target.mkdir()
    sentinel.symlink_to(directory_target, target_is_directory=True)
    assert "sentinela regular" in storage.nas_status().detail
    sentinel.unlink()
    sentinel.mkdir()
    assert "sentinela regular" in storage.nas_status().detail


def test_nas_write_probe_is_removed_after_validation(tmp_path: Path, monkeypatch) -> None:
    storage, _mount, nas_root = build_nas_storage(tmp_path, monkeypatch)
    (nas_root / ".homelab-nas").write_text("homelab\n", encoding="utf-8")
    destination = nas_root / "media"
    destination.mkdir()

    status = storage.require_nas_path(destination, require_write=True)

    assert status.available
    assert not list(destination.glob(".homelab-write-test-*"))


def test_nas_free_space_guard_fails_before_writing(tmp_path: Path, monkeypatch) -> None:
    storage, _mount, nas_root = build_nas_storage(tmp_path, monkeypatch)
    (nas_root / ".homelab-nas").write_text("homelab\n", encoding="utf-8")
    fake_stats = SimpleNamespace(f_bavail=1, f_frsize=1)
    monkeypatch.setattr(os, "statvfs", lambda _path: fake_stats)

    with pytest.raises(NasUnavailableError, match="Espacio insuficiente"):
        storage.require_nas_path(nas_root / "backups", min_free_bytes=MIN_BACKUP_FREE_BYTES)


def test_systemd_quote_rejects_line_breaks_and_escapes_specifiers() -> None:
    assert _systemd_quote('/tmp/config con espacios/100%.json') == '"/tmp/config con espacios/100%%.json"'
    with pytest.raises(ValueError):
        _systemd_quote("/tmp/linea\nnueva")


class CapturingSystemdInstaller(SystemdInstaller):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.units: dict[str, str] = {}

    def _install(self, name: str, content: str, mode: str = "0644") -> None:
        self.units[name] = content


class SuccessfulRunner:
    def run(self, args, **_kwargs) -> CommandResult:
        command = tuple(str(item) for item in args)
        return CommandResult(command, 0, "", "", 0.0)


def test_generated_systemd_units_quote_config_paths_and_parse(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config con espacios" / "config 100%.json"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg cache"))
    context = AppContext.build(ROOT, config_override=str(config_path))
    context.paths.prepare()
    config = default_config(context.paths.user, context.paths.home)
    config["duckdns"] = {"base_domain": "example.duckdns.org", "enabled": True}
    installer = CapturingSystemdInstaller(context, config, SuccessfulRunner())  # type: ignore[arg-type]

    installer.install_all()

    assert len(installer.units) == 10
    start = installer.units["homelab-start.service"]
    assert f'--config "{str(config_path).replace("%", "%%")}"' in start
    unit_dir = tmp_path / "units"
    unit_dir.mkdir()
    for name, content in installer.units.items():
        (unit_dir / name).write_text(content, encoding="utf-8")
    if shutil.which("systemd-analyze"):
        result = subprocess.run(
            ["systemd-analyze", "verify", *[str(path) for path in sorted(unit_dir.iterdir())]],
            text=True,
            capture_output=True,
            check=False,
        )
        parser_errors = (
            "Failed to parse",
            "Invalid argument",
            "Missing '='",
            "Unknown key name",
            "Executable path is not absolute",
        )
        assert not any(error in result.stderr for error in parser_errors), result.stderr

# --- Matriz de fault injection del flujo apply ---------------------------------

class ApplyStorage:
    def __init__(self, config: dict[str, Any], data_path: Path) -> None:
        self.config = config
        self.data_path = data_path

    def resolve_paths(self, _app_id: str, _catalog) -> tuple[dict[str, str], bool]:
        return {"data": str(self.data_path)}, False

    def prepare_paths(self, _app_id: str, _catalog, paths: dict[str, str]) -> None:
        for path in paths.values():
            Path(path).mkdir(parents=True, exist_ok=True)


class ApplyBackup:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config


class ApplyHooks:
    def __init__(self, context: AppContext, config: dict[str, Any], fail_stage: str) -> None:
        self.context = context
        self.config = config
        self.fail_stage = fail_stage
        self.calls: list[str] = []

    def run(self, app_id: str, hook: str, *, app_dir: Path, storage_paths: dict[str, str], **_kwargs) -> None:
        self.calls.append(hook)
        if hook == "configure":
            (app_dir / ".env").write_text("APP=test\n", encoding="utf-8")
            secret = self.context.paths.secrets_dir / f"{app_id}.env"
            secret.write_text("PASSWORD=generated-secret\n", encoding="utf-8")
            data = Path(storage_paths["data"]) / "created.txt"
            data.write_text("temporal", encoding="utf-8")
        if self.fail_stage == hook:
            raise RuntimeError(f"fallo inyectado en {hook}")


class ApplyDocker:
    def __init__(self, fail_stage: str) -> None:
        self.fail_stage = fail_stage
        self.calls: list[tuple[str, ...]] = []

    def project_running(self, _app_dir: Path) -> bool:
        return False

    def compose_unlocked(self, _app_dir: Path, args: list[str], **_kwargs) -> CommandResult:
        self.calls.append(tuple(args))
        if self.fail_stage == "compose_config":
            raise RuntimeError("fallo inyectado en compose_config")
        return CommandResult(tuple(args), 0, "{}", "", 0.0)

    def pull_references(self, _references: list[str]) -> None:
        if self.fail_stage == "pull":
            raise RuntimeError("fallo inyectado en pull")

    def write_image_lock(self, app_dir: Path) -> list[dict[str, str]]:
        (app_dir / "compose.lock.yaml").write_text("services: {}\n", encoding="utf-8")
        if self.fail_stage == "image_lock":
            raise RuntimeError("fallo inyectado en image_lock")
        return [
            {
                "service": "app",
                "reference": "example/test:1.0",
                "resolved": "example/test@sha256:abc",
                "image_id": "sha256:abc",
            }
        ]

    def compose(self, _app_dir: Path, args: list[str], **_kwargs) -> CommandResult:
        self.calls.append(tuple(args))
        if args and args[0] == "up" and self.fail_stage == "deploy":
            raise RuntimeError("fallo inyectado en deploy")
        return CommandResult(tuple(args), 0, "", "", 0.0)


class ApplyHealth:
    def __init__(self, fail_stage: str) -> None:
        self.fail_stage = fail_stage

    def wait(self, *_args, **_kwargs) -> None:
        if self.fail_stage == "healthcheck":
            raise RuntimeError("fallo inyectado en healthcheck")


def build_apply_executor(tmp_path: Path, monkeypatch, fail_stage: str):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    context = AppContext.build(ROOT)
    context.paths.prepare()
    local_root = tmp_path / "dockers"
    data_path = local_root / "fault-app" / "data" / "payload"
    module_dir = tmp_path / "fault-module"
    module_dir.mkdir()
    compose = module_dir / "compose.yaml"
    compose.write_text("name: fault-app\nservices: {}\n", encoding="utf-8")
    (module_dir / "app.json").write_text('{"schema_version":4,"id":"fault-app"}\n', encoding="utf-8")
    (module_dir / "versions.json").write_text('{"recommended":"1.0"}\n', encoding="utf-8")
    module = SimpleNamespace(
        id="fault-app",
        checksum="fault-checksum",
        compose_file=compose,
        module_dir=module_dir,
        host_ports=(),
        backup={"supported": False},
        raw={"schema_version": 4},
        proxy=SimpleNamespace(enabled=False, default_access="none"),
        versions=SimpleNamespace(
            images=(SimpleNamespace(reference="example/test:{version}", versioned=True),)
        ),
    )
    catalog = FakeCatalog(module)
    config = default_config(context.paths.user, context.paths.home)
    config["local_root"] = str(local_root)
    config["storage"].update(
        {
            "mode": "local",
            "active_backend": "local",
            "pinned": True,
            "backup_root": str(local_root / "backups"),
        }
    )
    config["apps"]["fault-app"] = {
        "selected": True,
        "version": "1.0",
        "domain": "",
        "access": "none",
        "uses_nas": False,
        "storage_paths": {},
    }
    config_store = ConfigStore(context.paths.config_file, context.paths.user, context.paths.home)
    config_store.save(config)
    version_lock = VersionLockStore(context.paths.versions_lock, "4.1.0")
    version_lock.load()
    state = StateStore(context.paths.state_db).open()
    docker = ApplyDocker(fail_stage)
    storage = ApplyStorage(config, data_path)
    hooks = ApplyHooks(context, config, fail_stage)
    backup = ApplyBackup(config)
    executor = ApplicationExecutor(
        context,
        config_store,
        config,
        catalog,  # type: ignore[arg-type]
        state,
        version_lock,
        CommandRunner(),
        docker,  # type: ignore[arg-type]
        storage,  # type: ignore[arg-type]
        hooks,  # type: ignore[arg-type]
        ApplyHealth(fail_stage),  # type: ignore[arg-type]
        backup,  # type: ignore[arg-type]
        service_factory=lambda updated: (
            ApplyStorage(updated, data_path),
            ApplyHooks(context, updated, fail_stage),
            ApplyHealth(fail_stage),
            ApplyBackup(updated),
        ),
    )
    if fail_stage == "precheck":
        executor._check_ports = (  # type: ignore[method-assign]
            lambda _app_id: (_ for _ in ()).throw(RuntimeError("fallo inyectado en precheck"))
        )
    else:
        executor._check_ports = lambda _app_id: None  # type: ignore[method-assign]
    if fail_stage == "commit_lock":
        original_update = version_lock.update_app

        def fail_lock(*args, **kwargs) -> None:
            original_update(*args, **kwargs)
            raise RuntimeError("fallo inyectado en commit_lock")

        version_lock.update_app = fail_lock  # type: ignore[method-assign]
    if fail_stage == "commit_state":
        original_upsert = state.upsert_application

        def fail_state(*args, **kwargs) -> None:
            original_upsert(*args, **kwargs)
            raise RuntimeError("fallo inyectado en commit_state")

        state.upsert_application = fail_state  # type: ignore[method-assign]
    return executor, state, config_store, version_lock, deepcopy(config), data_path, docker


@pytest.mark.parametrize(
    "fail_stage",
    [
        "precheck",
        "compose_config",
        "configure",
        "pre_apply",
        "pre_install",
        "pull",
        "image_lock",
        "deploy",
        "healthcheck",
        "post_install",
        "post_apply",
        "commit_lock",
        "commit_state",
    ],
)
def test_new_install_rolls_back_at_every_fault_boundary(tmp_path: Path, monkeypatch, fail_stage: str) -> None:
    executor, state, config_store, version_lock, original_config, data_path, docker = build_apply_executor(
        tmp_path, monkeypatch, fail_stage
    )
    original_lock = deepcopy(version_lock.data)
    operation_id = state.begin_operation("apply")
    plan = ApplicationPlan(
        app_id="fault-app",
        name="Fault App",
        action="install",
        current_version=None,
        target_version="1.0",
        dependencies=(),
        storage=(),
        domain=None,
    )
    try:
        with pytest.raises(RuntimeError, match="fallo inyectado"):
            executor.apply_one(operation_id, plan)

        assert state.application("fault-app") is None
        assert config_store.load() == original_config
        assert version_lock.load() == original_lock
        assert not (executor.context.paths.secrets_dir / "fault-app.env").exists()
        assert not data_path.exists()
        assert not (Path(original_config["local_root"]) / "fault-app").exists()
        step = state.db.execute(
            "SELECT status FROM operation_steps WHERE operation_id=? AND app_id=? AND step='rollback'",
            (operation_id, "fault-app"),
        ).fetchone()
        assert step and step[0] == "succeeded"
        if fail_stage in {"deploy", "healthcheck", "post_install", "post_apply", "commit_lock", "commit_state"}:
            assert ("down",) in docker.calls
    finally:
        state.close()
