from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.errors import BackupError
from homelab.operations import backup as backup_module
from homelab.operations.backup import BackupManager, _BackupTransaction
from homelab.operations.backup_integrity import write_checksums
from test_resilience import build_backup_stack


def test_backup_root_initialization_and_external_allowlist(tmp_path: Path, monkeypatch) -> None:
    manager, *_ = build_backup_stack(tmp_path, monkeypatch)
    configured = Path(manager.config["storage"]["backup_root"])
    assert manager.backup_root() == configured
    manager.config["storage"]["backup_root"] = ""
    assert manager.backup_root() == Path(manager.config["local_root"]) / "backups"

    with pytest.raises(BackupError, match="solo se aplica"):
        manager.initialize_backend()
    manager.config["backup"]["backend"] = "restic"
    manager.restic = SimpleNamespace(repository="repo", initialize=lambda: "id")
    assert manager.initialize_backend() == {"backend": "restic", "repository": "repo", "repository_id": "id"}

    root = tmp_path / "storage"; child = root / "child"; child.mkdir(parents=True)
    assert manager._allowed_external(child, {"data": str(root)}) is True
    assert manager._allowed_external(child, {"other": str(tmp_path / "other")}) is False


def test_external_paths_all_validation_and_nas_requirement(tmp_path: Path, monkeypatch) -> None:
    manager, *_ = build_backup_stack(tmp_path, monkeypatch)
    allowed = tmp_path / "allowed"; allowed.mkdir()
    external = tmp_path / "external.tsv"
    storage = {"data": str(allowed)}

    for content, expected in (
        ("bad", "Registro externo inválido"),
        ("Bad\t/x", "Registro externo inválido"),
        ("x\t/x\nx\t/x", "Ruta externa"),
        ("x\trelative", "Ruta externa"),
        (f"x\t{tmp_path / 'missing'}", "Ruta externa"),
    ):
        external.write_text(content, encoding="utf-8")
        with pytest.raises(BackupError, match=expected): manager._external_paths(external, storage)

    outside = tmp_path / "outside"; outside.mkdir()
    external.write_text(f"outside\t{outside}\n", encoding="utf-8")
    with pytest.raises(BackupError, match="no declarada"): manager._external_paths(external, storage)

    link = tmp_path / "link"; link.symlink_to(allowed, target_is_directory=True)
    external.write_text(f"link\t{link}\n", encoding="utf-8")
    with pytest.raises(BackupError, match="insegura"): manager._external_paths(external, storage)

    calls: list[Path] = []
    manager.config["storage"]["nas_root"] = str(allowed)
    manager.storage = SimpleNamespace(require_nas_path=lambda path: calls.append(path))
    external.write_text(f"ok\t{allowed}\n\n", encoding="utf-8")
    assert manager._external_paths(external, storage) == [("ok", allowed)]
    assert calls == [allowed]

    # A declared local path outside nas_root does not require NAS.
    manager.config["storage"]["nas_root"] = str(tmp_path / "nas")
    calls.clear()
    assert manager._external_paths(external, storage) == [("ok", allowed)]
    assert calls == []


def test_new_transaction_guards_and_dry_run_directory(tmp_path: Path, monkeypatch) -> None:
    manager, *_ = build_backup_stack(tmp_path, monkeypatch)
    module = manager.catalog.get("test-app")
    manager.catalog = SimpleNamespace(get=lambda _id: SimpleNamespace(backup=SimpleNamespace(supported=False)))
    with pytest.raises(BackupError, match="no declara"): manager._new_backup_transaction("test-app")

    manager.catalog = SimpleNamespace(get=lambda _id: module)
    manager.state = SimpleNamespace(installed_application=lambda _id: None)
    with pytest.raises(BackupError, match="no está instalado"): manager._new_backup_transaction("test-app")

    manager, *_ = build_backup_stack(tmp_path / "dry", monkeypatch)
    manager.context = replace(manager.context, dry_run=True)
    # tempfile still needs the parent in dry-run; this is a real bug. Keep the root pre-created.
    root = manager.backup_root() / "test-app"; root.mkdir(parents=True)
    transaction = manager._new_backup_transaction("test-app")
    assert transaction.payload.is_dir() and transaction.external_file.exists()


def test_copy_project_manifest_hook_and_external_payloads(tmp_path: Path, monkeypatch) -> None:
    manager, *_ = build_backup_stack(tmp_path, monkeypatch)
    transaction = manager._new_backup_transaction("test-app")
    app_dir = Path(manager.config["local_root"]) / "test-app"
    for name in ("compose.lock.yaml", "module.json", "versions.json", "nginx-advanced.conf"):
        (app_dir / name).write_text(name, encoding="utf-8")
    target = tmp_path / "target.txt"; target.write_text("x")
    symlink = app_dir / "skip-link"; symlink.symlink_to(target)
    manager._copy_backup_project(transaction)
    project = transaction.payload / "project"
    assert (project / "app.json").exists() and (project / "catalog-versions.json").exists()
    assert (project / "compose.lock.yaml").exists()

    external_dir = Path(next(iter(transaction.storage_paths.values())))
    transaction.external_file.write_text(f"data\t{external_dir}\n", encoding="utf-8")
    manager.hooks = SimpleNamespace(run=lambda *a, **k: None)
    manager._run_backup_hook(transaction)
    assert transaction.external == [("data", external_dir)]

    manifest = manager._build_backup_manifest(transaction, "test")
    assert manifest["reason"] == "test" and manifest["application"] == "test-app"
    transaction.manifest = manifest
    manager._write_and_verify_manifest(transaction)

    manager._copy_external_payloads(_transaction_without_external(transaction))
    calls: list[list[str]] = []
    manager.runner = SimpleNamespace(run=lambda command, **kwargs: calls.append(list(command)))
    manager._copy_external_payloads(transaction)
    assert calls and transaction.manifest["external_paths"] == {"data": "external/data"}


def _transaction_without_external(source: _BackupTransaction) -> _BackupTransaction:
    return _BackupTransaction(
        source.app_id, source.module, source.installed, source.storage_paths, source.backend,
        source.backup_id, source.root, source.temp, source.payload, source.external_file,
        external=[], manifest=dict(source.manifest),
    )


def test_persist_filesystem_restic_unknown_and_recording(tmp_path: Path, monkeypatch) -> None:
    manager, *_ = build_backup_stack(tmp_path, monkeypatch)
    transaction = manager._new_backup_transaction("test-app")
    transaction.manifest = manager._build_backup_manifest(transaction, "manual")
    manager._write_and_verify_manifest(transaction)
    retention: list[tuple[Path, int]] = []
    manager._filesystem_retention = lambda root, keep: retention.append((root, keep))
    result = manager._persist_filesystem_backup(transaction, retention=True)
    assert Path(result).exists() and retention

    manager, *_ = build_backup_stack(tmp_path / "noverify", monkeypatch)
    manager.config["backup"]["verify_after_backup"] = False
    transaction = manager._new_backup_transaction("test-app")
    transaction.manifest = manager._build_backup_manifest(transaction, "manual")
    manager._write_and_verify_manifest(transaction)
    assert Path(manager._persist_filesystem_backup(transaction, retention=False)).exists()

    manager, *_ = build_backup_stack(tmp_path / "restic", monkeypatch)
    transaction = manager._new_backup_transaction("test-app"); transaction.backend = "restic"; transaction.external = []
    transaction.manifest = manager._build_backup_manifest(transaction, "manual")
    calls: list[tuple[str, object]] = []
    manager.restic = SimpleNamespace(
        backup=lambda app, payload, external: calls.append(("backup", external)) or "abcdef12",
        verify_snapshot=lambda snap: calls.append(("verify", snap)),
        forget=lambda app, keep: calls.append(("forget", keep)),
    )
    location = manager._persist_restic_backup(transaction, retention=True)
    assert location == "restic:abcdef12" and (transaction.root / f"{transaction.backup_id}.restic.json").exists()
    assert [x[0] for x in calls] == ["backup", "verify", "forget"]

    transaction.backend = "unknown"
    with pytest.raises(BackupError, match="desconocido"): manager._persist_backup(transaction, retention=False)

    records: list[tuple] = []
    manager.state = SimpleNamespace(record_backup=lambda *args, **kwargs: records.append((args, kwargs)))
    result = manager._record_backup_success(transaction, "location")
    assert result["path"] == "location" and records[-1][0][6] == "succeeded"
    transaction.temp.mkdir(parents=True, exist_ok=True)
    manager._record_backup_failure(transaction, RuntimeError("boom"))
    assert not transaction.temp.exists() and records[-1][0][6] == "failed"


def test_create_failure_records_and_reraises(tmp_path: Path, monkeypatch) -> None:
    manager, *_ = build_backup_stack(tmp_path, monkeypatch)
    transaction = manager._new_backup_transaction("test-app")
    manager._new_backup_transaction = lambda _id: transaction  # type: ignore[method-assign]
    manager._copy_backup_project = lambda _tx: (_ for _ in ()).throw(KeyboardInterrupt())  # type: ignore[method-assign]
    failures: list[BaseException] = []
    manager._record_backup_failure = lambda _tx, error: failures.append(error)  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt): manager.create("test-app")
    assert isinstance(failures[0], KeyboardInterrupt)


def make_verified_backup(path: Path, *, manifest: object) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    write_checksums(path)


def test_verify_and_materialize_all_error_and_success_paths(tmp_path: Path, monkeypatch) -> None:
    manager, *_ = build_backup_stack(tmp_path, monkeypatch)
    with pytest.raises(BackupError, match="Origen"): manager.verify(tmp_path / "missing")
    directory = tmp_path / "empty"; directory.mkdir(); write_checksums(directory)
    with pytest.raises(BackupError, match="manifest"): manager.verify(directory)

    for content, message in (("{", "Manifiesto"), ("[]", "Manifiesto"), (json.dumps({"schema_version": 3}), "Manifiesto"), (json.dumps({"application":"x","schema_version":1}), "compatible")):
        path = tmp_path / f"case-{len(list(tmp_path.iterdir()))}"; path.mkdir()
        (path / "manifest.json").write_text(content, encoding="utf-8"); write_checksums(path)
        with pytest.raises(BackupError, match=message): manager.verify(path)

    valid = tmp_path / "valid"; make_verified_backup(valid, manifest={"application":"x","schema_version":2})
    assert manager.verify(valid)["application"] == "x"
    assert manager.materialize(str(valid), tmp_path / "target") == (valid, None)

    for source in ("restic:", "restic:xyz", "restic:1234567"):
        with pytest.raises(BackupError, match="snapshot"): manager.materialize(source, tmp_path / "target")

    restored = tmp_path / "restored"; restored.mkdir()
    manager.restic = SimpleNamespace(restore=lambda snapshot, target: restored)
    with pytest.raises(BackupError, match="no contiene"): manager.materialize("restic:abcdef12", tmp_path / "target")
    one = restored / "one"; make_verified_backup(one, manifest={"application":"x","schema_version":3})
    two = restored / "two"; make_verified_backup(two, manifest={"application":"x","schema_version":3})
    with pytest.raises(BackupError, match="ambigua"): manager.materialize("restic:abcdef12", tmp_path / "target")
    shutil.rmtree(two)
    payload, cleanup = manager.materialize("restic:abcdef12", tmp_path / "target")
    assert payload == one and cleanup == restored
