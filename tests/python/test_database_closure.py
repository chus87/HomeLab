from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from homelab.db import StateStore
from homelab.db.connection import open_database
from homelab.db.migrations import SCHEMA_VERSION, _backup_database, _current_version, apply_migrations
from homelab.db.repositories.operations import OperationsRepository, current_boot_id, process_alive
from homelab.db.unit_of_work import TransactionManager, UnitOfWork
from homelab.errors import ConfigurationError


def app_snapshot() -> dict[str, object]:
    return {
        "version": "1.2.3",
        "enabled": True,
        "uses_nas": False,
        "module_schema": 1,
        "module_checksum": "abc",
        "storage_paths": {"data": "/srv/data"},
        "image_lock": [{"image": "example:1"}],
        "installed_at": "2025-01-01T00:00:00+00:00",
        "updated_at": "2025-01-01T00:00:00+00:00",
        "last_backup": None,
        "last_backup_path": None,
        "last_backup_id": None,
        "last_restore": None,
        "last_restore_source": None,
        "last_restore_version": None,
    }


def test_open_database_symlink_and_migration_failure_cleanup(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "target.db"
    target.touch()
    link = tmp_path / "state.db"
    link.symlink_to(target)
    with pytest.raises(ConfigurationError):
        open_database(link)

    path = tmp_path / "broken.db"
    closed: list[bool] = []
    real_connect = sqlite3.connect

    class Wrapped:
        def __init__(self, inner): self.inner = inner
        def __getattr__(self, name): return getattr(self.inner, name)
        def close(self): closed.append(True); self.inner.close()

    monkeypatch.setattr("homelab.db.connection.sqlite3.connect", lambda *a, **k: Wrapped(real_connect(*a, **k)))
    monkeypatch.setattr("homelab.db.connection.apply_migrations", lambda *a: (_ for _ in ()).throw(RuntimeError("migration")))
    with pytest.raises(RuntimeError):
        open_database(path)
    assert closed == [True]


def test_migrations_backup_future_skip_and_rollback(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "state.db"
    conn = sqlite3.connect(path)
    assert _current_version(conn) == 0
    assert _backup_database(conn, path, 0) is None
    conn.execute("CREATE TABLE sample(x INTEGER)")
    conn.execute("INSERT INTO sample VALUES(1)")
    conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES(1,'now')")
    conn.commit()
    backup = _backup_database(conn, path, 1)
    assert backup is not None and backup.exists()
    assert _backup_database(conn, path, 1) == backup

    conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES(99,'now')")
    conn.commit()
    with pytest.raises(ConfigurationError, match="más nuevo"):
        apply_migrations(conn, path)
    conn.close()

    fresh = sqlite3.connect(tmp_path / "failure.db")
    import homelab.db.migrations as migrations
    original = migrations.MIGRATIONS
    def failing(connection):
        connection.execute("CREATE TABLE should_rollback(x INTEGER)")
        raise RuntimeError("fail")
    monkeypatch.setattr(migrations, "MIGRATIONS", ((1, failing),))
    monkeypatch.setattr(migrations, "SCHEMA_VERSION", 1)
    with pytest.raises(RuntimeError): apply_migrations(fresh, tmp_path / "failure.db")
    assert fresh.execute("SELECT name FROM sqlite_master WHERE name='should_rollback'").fetchone() is None
    fresh.close()
    monkeypatch.setattr(migrations, "MIGRATIONS", original)


def test_process_environment_liveness_and_abandoned_marking(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(Path, "read_text", lambda self, **kwargs: (_ for _ in ()).throw(OSError()))
    assert current_boot_id() == ""
    assert process_alive(0) is False
    monkeypatch.setattr(os, "kill", lambda *a: (_ for _ in ()).throw(ProcessLookupError()))
    assert process_alive(123) is False
    monkeypatch.setattr(os, "kill", lambda *a: (_ for _ in ()).throw(PermissionError()))
    assert process_alive(123) is True
    monkeypatch.setattr(os, "kill", lambda *a: None)
    assert process_alive(123) is True

    with StateStore(tmp_path / "state.db") as state:
        repo = state.operations_repository
        repo.boot_id = "current"
        op = repo.begin("apply")
        row = state.db.execute("SELECT * FROM operations WHERE operation_id=?", (op,)).fetchone()
        assert repo._alive(row) is True
        state.db.execute("UPDATE operations SET hostname='other' WHERE operation_id=?", (op,)); state.db.commit()
        row = state.db.execute("SELECT * FROM operations WHERE operation_id=?", (op,)).fetchone()
        assert repo._alive(row) is False
        state.db.execute("UPDATE operations SET hostname=?,boot_id='other' WHERE operation_id=?", (state.hostname, op)); state.db.commit()
        row = state.db.execute("SELECT * FROM operations WHERE operation_id=?", (op,)).fetchone()
        assert repo._alive(row) is False
        state.db.execute("UPDATE operations SET boot_id='',owner_pid=0,heartbeat_at='bad' WHERE operation_id=?", (op,)); state.db.commit()
        row = state.db.execute("SELECT * FROM operations WHERE operation_id=?", (op,)).fetchone()
        assert repo._alive(row) is False
        recent = datetime.now().astimezone().isoformat()
        state.db.execute("UPDATE operations SET heartbeat_at=? WHERE operation_id=?", (recent, op)); state.db.commit()
        row = state.db.execute("SELECT * FROM operations WHERE operation_id=?", (op,)).fetchone()
        assert repo._alive(row) is True
        state.db.execute("UPDATE operations SET heartbeat_at='bad' WHERE operation_id=?", (op,)); state.db.commit()
        repo.mark_abandoned()
        assert repo.get(op).status == "failed"  # type: ignore[union-attr]
        repo.mark_abandoned()  # no rows branch


def test_state_store_closed_guards_legacy_errors_and_repositories(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")
    for access in (
        lambda: store.db,
        lambda: store.applications_repository,
        lambda: store.operations_repository,
        lambda: store.backups_repository,
        lambda: store.domains_repository,
        lambda: store.nas_repository,
        lambda: store.restic_repository,
        lambda: store.repositories,
        lambda: store.unit_of_work(),
    ):
        with pytest.raises(RuntimeError, match="no está abierto"):
            access()

    legacy = tmp_path / "legacy.json"
    legacy.write_text("[]", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="objeto JSON"):
        StateStore(tmp_path / "bad.db", legacy).open()
    legacy.write_text("{", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="No se pudo importar"):
        StateStore(tmp_path / "bad2.db", legacy).open()

    legacy.write_text(json.dumps({"installed": {"skip": "bad"}, "nas": "bad"}), encoding="utf-8")
    with StateStore(tmp_path / "ok.db", legacy) as state:
        assert state.repositories.applications is state.applications_repository
        assert state.get_metadata("missing", "default") == "default"
        state.set_metadata("x", "1")
        assert state.get_metadata("x") == "1"
        state._import_legacy_once()  # idempotent branch


def test_application_backup_operation_domain_nas_restic_repository_contracts(tmp_path: Path) -> None:
    with StateStore(tmp_path / "state.db") as state:
        assert state.installed_application("demo") is None
        assert state.application("demo") is None
        state.upsert_application("demo", version="1", enabled=True, uses_nas=False, module_schema=1,
                                 module_checksum="sum", storage_paths={"data": "/srv/data"}, image_lock=[])
        first = state.installed_application("demo")
        assert first is not None
        state.upsert_application("demo", version="2", enabled=False, uses_nas=True, module_schema=2,
                                 module_checksum="sum2", storage_paths={}, image_lock=[{"x": 1}])
        assert state.application("demo")["version"] == "2"  # type: ignore[index]
        assert "demo" in state.applications()
        state.set_application_enabled("demo", True)
        snapshot = app_snapshot()
        state.restore_application("demo", snapshot)
        assert state.application("demo")["version"] == "1.2.3"  # type: ignore[index]
        state.restore_application("demo", None)
        assert state.application("demo") is None

        state.restore_application("demo", snapshot)
        plan = {"preconditions": {"a": 1}, "applications": []}
        op = state.begin_operation("apply", plan=plan, parent_operation_id="parent", retry_of="old")
        state.heartbeat_operation(op)
        state.step(op, "demo", "configure", "running", "start")
        state.step(op, "demo", "configure", "succeeded", "done")
        state.step(op, "demo", "commit", "skipped", "skip")
        state.step(op, "", "apply", "failed", "")
        assert state.operation(op) is not None
        assert state.operations(limit=0) and state.operations(limit=9999, command="apply")
        assert len(state.operation_steps(op)) == 3
        assert state.completed_operation_apps(op) == {"demo"}
        assert state.operation_step_detail(op, "demo", "configure") == "done"
        assert state.operation_step_detail(op, "demo", "missing") is None
        state.finish_operation(op, "failed", error_type="E", error_message="bad", rollback_status="failed")
        assert state.resumable_operation_record() is not None
        assert state.resumable_operation() is not None
        state.mark_operation_rolled_back(op, "rollback-op")
        assert state.operation(op).status == "rolled_back"  # type: ignore[union-attr]
        assert state.resumable_operation() is None

        state.record_health("demo", "http", "healthy", 10, 1, "ok")
        assert state.backup("missing") is None
        state.record_backup("b1", "demo", "filesystem", "/backup", "1", "online", "failed", {}, False)
        assert state.backup_record("b1") is not None
        state.record_backup("b1", "demo", "filesystem", "/backup", "1", "online", "succeeded", {"x": 1}, True)
        assert state.backup("b1")["verified_at"] is not None  # type: ignore[index]
        restore = state.begin_restore("demo", "/backup", "b1")
        state.finish_restore(restore, "failed", "bad", "succeeded")
        restore = state.begin_restore("demo", "/backup")
        state.finish_restore(restore, "succeeded")
        state.finish_restore("missing", "succeeded")

        assert state.update_nas(False, []) is False
        assert state.update_nas(True, ["demo"], "mounted") is True
        assert state.nas()["available"] is True
        assert state.update_nas(True, ["demo"]) is False

        assert state.backup_repository("repo") is None
        state.record_backup_repository("repo", backend="local", repository_id="id", mountpoint="/mnt", filesystem="ext4")
        assert state.restic_repository_record("repo") is not None
        assert state.backup_repository("repo")["repository_id"] == "id"  # type: ignore[index]

        assert state.managed_dns() == {}
        state.set_managed_dns("demo.example", "demo", "10.0.0.2")
        dns_snapshot = state.managed_dns(); assert dns_snapshot["demo.example"]["app_id"] == "demo"
        state.restore_managed_dns(dns_snapshot)
        state.remove_managed_dns("demo.example")
        assert state.managed_dns() == {}

        assert state.managed_proxy_hosts() == {}
        state.set_managed_proxy("demo", "demo.example", 1, 2)
        proxy_snapshot = state.managed_proxy_hosts(); assert proxy_snapshot["demo"]["remote_id"] == 1
        state.restore_managed_proxy_hosts(proxy_snapshot)
        state.remove_managed_proxy("demo")
        assert state.managed_proxy_hosts() == {}


def test_unit_of_work_state_machine_registry_and_nested_savepoints() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE sample(value INTEGER)")
    manager = TransactionManager.for_connection(connection)
    assert TransactionManager.for_connection(connection) is manager
    assert manager.active is False

    outer = UnitOfWork(manager, immediate=False)
    with outer:
        assert manager.active
        connection.execute("INSERT INTO sample VALUES(1)")
        with UnitOfWork(manager) as inner:
            connection.execute("INSERT INTO sample VALUES(2)")
            inner.commit()
        outer.commit()
    assert connection.execute("SELECT count(*) FROM sample").fetchone()[0] == 2

    with UnitOfWork(manager):
        connection.execute("INSERT INTO sample VALUES(3)")
    assert connection.execute("SELECT count(*) FROM sample").fetchone()[0] == 2

    active = UnitOfWork(manager)
    with active:
        with pytest.raises(RuntimeError, match="ya está activa"): active.__enter__()
        active.rollback()
    with pytest.raises(RuntimeError, match="no está activa"): active.commit()

    token = manager.begin(immediate=True)
    with pytest.raises(RuntimeError, match="LIFO"): manager.commit("wrong")
    manager.rollback(token)
    TransactionManager.release(connection)
    assert id(connection) not in TransactionManager._registry
    TransactionManager.release(connection)
    connection.close()


def test_transaction_manager_starts_root_transaction_and_returns_root_token() -> None:
    connection = sqlite3.connect(":memory:")
    statements: list[str] = []
    connection.set_trace_callback(statements.append)
    manager = TransactionManager.for_connection(connection)
    token = manager.begin(immediate=True)
    assert token is None
    assert any(statement == "BEGIN IMMEDIATE" for statement in statements)
    manager.rollback(token)
    TransactionManager.release(connection)
    connection.close()
