from __future__ import annotations

import json
import os
import socket
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Mapping

from ..errors import ConfigurationError
from ..models.operation import OperationRecord, OperationStep
from .schema import apply_migrations


def now() -> str:
    return datetime.now().astimezone().isoformat()


def current_boot_id() -> str:
    path = Path("/proc/sys/kernel/random/boot_id")
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class StateStore:
    def __init__(self, path: Path, legacy_state: Path | None = None) -> None:
        self.path = path
        self.legacy_state = legacy_state
        self.connection: sqlite3.Connection | None = None
        self.boot_id = current_boot_id()
        self.hostname = socket.gethostname()

    def open(self) -> "StateStore":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ConfigurationError(f"Se rechaza un enlace simbólico como estado: {self.path}")
        self.connection = sqlite3.connect(self.path, timeout=30.0)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = FULL")
        self.connection.execute("PRAGMA busy_timeout = 30000")
        apply_migrations(self.connection, self.path)
        os.chmod(self.path, 0o600)
        self._import_legacy_once()
        self.mark_abandoned_operations()
        return self

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def __enter__(self) -> "StateStore":
        return self.open()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @property
    def db(self) -> sqlite3.Connection:
        if self.connection is None:
            raise RuntimeError("StateStore no está abierto")
        return self.connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            self.db.execute("BEGIN IMMEDIATE")
            yield self.db
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def get_metadata(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row else default

    def set_metadata(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.db.commit()

    def _import_legacy_once(self) -> None:
        if self.get_metadata("legacy_v31_imported") == "1":
            return
        if not self.legacy_state or not self.legacy_state.exists():
            self.set_metadata("legacy_v31_imported", "1")
            return
        try:
            data = json.loads(self.legacy_state.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ConfigurationError(f"No se pudo importar {self.legacy_state}: {exc}") from exc
        backup = self.legacy_state.with_name(f"{self.legacy_state.name}.v31-backup")
        if not backup.exists():
            backup.write_bytes(self.legacy_state.read_bytes())
            os.chmod(backup, 0o600)
        with self.transaction() as db:
            for app_id, item in data.get("installed", {}).items():
                db.execute(
                    """INSERT INTO applications(
                        app_id,version,enabled,uses_nas,module_schema,module_checksum,storage_json,
                        image_lock_json,installed_at,updated_at,last_backup,last_backup_path,last_backup_id,
                        last_restore,last_restore_source,last_restore_version
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(app_id) DO NOTHING""",
                    (
                        app_id,
                        str(item.get("version", "")),
                        int(bool(item.get("enabled", True))),
                        int(bool(item.get("uses_nas", False))),
                        item.get("module_schema"),
                        item.get("module_checksum"),
                        json.dumps(item.get("storage_paths", {})),
                        json.dumps(item.get("image_lock", [])),
                        item.get("installed_at"),
                        item.get("updated_at"),
                        item.get("last_backup"),
                        item.get("last_backup_path"),
                        item.get("last_backup_id"),
                        item.get("last_restore"),
                        item.get("last_restore_source"),
                        item.get("last_restore_version"),
                    ),
                )
            nas = data.get("nas", {})
            db.execute(
                "UPDATE nas_state SET available=?,checked_at=?,last_change=?,stopped_apps_json=? WHERE singleton=1",
                (
                    int(bool(nas.get("available", False))),
                    nas.get("checked_at"),
                    nas.get("last_change"),
                    json.dumps(nas.get("stopped_apps", [])),
                ),
            )
            db.execute(
                "INSERT INTO metadata(key,value) VALUES('legacy_v31_imported','1') "
                "ON CONFLICT(key) DO UPDATE SET value='1'"
            )
            db.execute(
                "INSERT INTO metadata(key,value) VALUES('legacy_v31_source',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(self.legacy_state),),
            )

    def _operation_alive(self, row: sqlite3.Row) -> bool:
        owner_pid = int(row["owner_pid"] or 0)
        row_boot = str(row["boot_id"] or "")
        row_host = str(row["hostname"] or "")
        if row_host and row_host != self.hostname:
            return False
        if row_boot and self.boot_id and row_boot != self.boot_id:
            return False
        if owner_pid:
            return process_alive(owner_pid)
        heartbeat = str(row["heartbeat_at"] or row["started_at"] or "")
        try:
            return datetime.fromisoformat(heartbeat) > datetime.now().astimezone() - timedelta(minutes=5)
        except ValueError:
            return False

    def mark_abandoned_operations(self) -> None:
        rows = self.db.execute("SELECT * FROM operations WHERE status='running'").fetchall()
        abandoned = [row["operation_id"] for row in rows if not self._operation_alive(row)]
        if not abandoned:
            return
        stamp = now()
        with self.transaction() as db:
            db.executemany(
                "UPDATE operations SET status='failed', finished_at=?, error_type='Interrupted', "
                "error_message='La ejecución anterior terminó sin cerrar la operación' WHERE operation_id=?",
                ((stamp, operation_id) for operation_id in abandoned),
            )

    @staticmethod
    def _application_row(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["storage_paths"] = json.loads(result.pop("storage_json") or "{}")
        result["image_lock"] = json.loads(result.pop("image_lock_json") or "[]")
        result["enabled"] = bool(result["enabled"])
        result["uses_nas"] = bool(result["uses_nas"])
        return result

    def application(self, app_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM applications WHERE app_id=?", (app_id,)).fetchone()
        return self._application_row(row) if row else None

    def applications(self) -> dict[str, dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM applications ORDER BY app_id").fetchall()
        return {str(row["app_id"]): self._application_row(row) for row in rows}

    def upsert_application(
        self,
        app_id: str,
        *,
        version: str,
        enabled: bool,
        uses_nas: bool,
        module_schema: int,
        module_checksum: str,
        storage_paths: dict[str, str],
        image_lock: list[dict[str, Any]],
    ) -> None:
        existing = self.application(app_id)
        stamp = now()
        installed_at = existing.get("installed_at") if existing else stamp
        self.db.execute(
            """INSERT INTO applications(
                app_id,version,enabled,uses_nas,module_schema,module_checksum,storage_json,image_lock_json,installed_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(app_id) DO UPDATE SET
                version=excluded.version,enabled=excluded.enabled,uses_nas=excluded.uses_nas,
                module_schema=excluded.module_schema,module_checksum=excluded.module_checksum,
                storage_json=excluded.storage_json,image_lock_json=excluded.image_lock_json,updated_at=excluded.updated_at""",
            (
                app_id,
                version,
                int(enabled),
                int(uses_nas),
                module_schema,
                module_checksum,
                json.dumps(storage_paths, sort_keys=True),
                json.dumps(image_lock, sort_keys=True),
                installed_at,
                stamp,
            ),
        )
        self.db.commit()

    def set_application_enabled(self, app_id: str, enabled: bool) -> None:
        self.db.execute("UPDATE applications SET enabled=?,updated_at=? WHERE app_id=?", (int(enabled), now(), app_id))
        self.db.commit()

    def restore_application(self, app_id: str, snapshot: dict[str, Any] | None) -> None:
        """Restaura exactamente una fila de aplicación o elimina una instalación no confirmada."""
        columns = (
            "app_id",
            "version",
            "enabled",
            "uses_nas",
            "module_schema",
            "module_checksum",
            "storage_json",
            "image_lock_json",
            "installed_at",
            "updated_at",
            "last_backup",
            "last_backup_path",
            "last_backup_id",
            "last_restore",
            "last_restore_source",
            "last_restore_version",
        )
        with self.transaction() as db:
            db.execute("DELETE FROM applications WHERE app_id=?", (app_id,))
            if snapshot is None:
                return
            values = {**snapshot, "app_id": app_id}
            values["enabled"] = int(bool(values.get("enabled", True)))
            values["uses_nas"] = int(bool(values.get("uses_nas", False)))
            values["storage_json"] = json.dumps(values.get("storage_paths", {}), sort_keys=True)
            values["image_lock_json"] = json.dumps(values.get("image_lock", []), sort_keys=True)
            placeholders = ",".join("?" for _ in columns)
            db.execute(
                f"INSERT INTO applications({','.join(columns)}) VALUES({placeholders})",
                tuple(values.get(column) for column in columns),
            )

    def begin_operation(
        self,
        command: str,
        *,
        plan: Mapping[str, Any] | None = None,
        parent_operation_id: str | None = None,
        retry_of: str | None = None,
    ) -> str:
        operation_id = f"op-{uuid.uuid4().hex}"
        stamp = now()
        preconditions = plan.get("preconditions") if plan else None
        self.db.execute(
            """INSERT INTO operations(
                operation_id,command,status,started_at,owner_pid,boot_id,hostname,heartbeat_at,
                plan_json,preconditions_json,parent_operation_id,retry_of
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                operation_id,
                command,
                "running",
                stamp,
                os.getpid(),
                self.boot_id,
                self.hostname,
                stamp,
                json.dumps(plan, sort_keys=True) if plan else None,
                json.dumps(preconditions, sort_keys=True) if preconditions else None,
                parent_operation_id,
                retry_of,
            ),
        )
        self.db.commit()
        return operation_id

    def heartbeat_operation(self, operation_id: str) -> None:
        self.db.execute(
            "UPDATE operations SET heartbeat_at=?,owner_pid=?,boot_id=?,hostname=? WHERE operation_id=? AND status='running'",
            (now(), os.getpid(), self.boot_id, self.hostname, operation_id),
        )
        self.db.commit()

    def step(self, operation_id: str, app_id: str, step: str, status: str, detail: str = "") -> None:
        stamp = now()
        finished = stamp if status in {"succeeded", "failed", "skipped"} else None
        with self.transaction() as db:
            db.execute(
                """INSERT INTO operation_steps(operation_id,app_id,step,status,detail,started_at,finished_at)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(operation_id,app_id,step) DO UPDATE SET
                    status=excluded.status,detail=excluded.detail,finished_at=excluded.finished_at""",
                (operation_id, app_id, step, status, detail, stamp, finished),
            )
            db.execute(
                "UPDATE operations SET current_app=?,current_step=?,heartbeat_at=? WHERE operation_id=?",
                (app_id or None, step, stamp, operation_id),
            )

    def finish_operation(
        self,
        operation_id: str,
        status: str,
        *,
        error_type: str | None = None,
        error_message: str | None = None,
        rollback_status: str | None = None,
    ) -> None:
        self.db.execute(
            "UPDATE operations SET status=?,finished_at=?,heartbeat_at=?,error_type=?,error_message=?,rollback_status=? WHERE operation_id=?",
            (status, now(), now(), error_type, error_message, rollback_status, operation_id),
        )
        self.db.commit()

    def operation(self, operation_id: str) -> OperationRecord | None:
        row = self.db.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
        return OperationRecord.from_mapping(dict(row)) if row else None

    def operations(self, *, limit: int = 20, command: str | None = None) -> list[OperationRecord]:
        bounded = max(1, min(int(limit), 500))
        if command:
            rows = self.db.execute(
                "SELECT * FROM operations WHERE command=? ORDER BY started_at DESC LIMIT ?",
                (command, bounded),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM operations ORDER BY started_at DESC LIMIT ?", (bounded,)
            ).fetchall()
        return [OperationRecord.from_mapping(dict(row)) for row in rows]

    def operation_steps(self, operation_id: str) -> list[OperationStep]:
        rows = self.db.execute(
            "SELECT * FROM operation_steps WHERE operation_id=? ORDER BY started_at, app_id, step",
            (operation_id,),
        ).fetchall()
        return [OperationStep.from_mapping(dict(row)) for row in rows]

    def completed_operation_apps(self, operation_id: str) -> set[str]:
        rows = self.db.execute(
            """SELECT DISTINCT app_id FROM operation_steps
            WHERE operation_id=? AND app_id<>'' AND status IN ('succeeded','skipped')
              AND step IN ('commit','stop','apply')""",
            (operation_id,),
        ).fetchall()
        return {str(row[0]) for row in rows}

    def operation_step_detail(self, operation_id: str, app_id: str, step: str) -> str | None:
        row = self.db.execute(
            "SELECT detail FROM operation_steps WHERE operation_id=? AND app_id=? AND step=?",
            (operation_id, app_id, step),
        ).fetchone()
        return str(row[0]) if row and row[0] else None

    def backup(self, backup_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM backups WHERE backup_id=?", (backup_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["manifest"] = json.loads(result.pop("manifest_json") or "{}")
        return result

    def resumable_operation(self, command: str = "apply") -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM operations WHERE command=? AND status IN ('failed','cancelled','partially_succeeded') ORDER BY started_at DESC LIMIT 1",
            (command,),
        ).fetchone()
        return dict(row) if row else None

    def resumable_operation_record(self, command: str = "apply") -> OperationRecord | None:
        row = self.resumable_operation(command)
        return OperationRecord.from_mapping(row) if row else None

    def mark_operation_rolled_back(self, operation_id: str, rollback_operation_id: str) -> None:
        self.db.execute(
            "UPDATE operations SET status='rolled_back', rollback_status=? WHERE operation_id=?",
            (f"succeeded:{rollback_operation_id}", operation_id),
        )
        self.db.commit()

    def record_health(self, app_id: str, strategy: str, status: str, duration_ms: int, attempts: int, detail: str = "") -> None:
        self.db.execute(
            "INSERT INTO healthchecks(app_id,checked_at,strategy,status,duration_ms,attempts,detail) VALUES(?,?,?,?,?,?,?)",
            (app_id, now(), strategy, status, duration_ms, attempts, detail),
        )
        self.db.commit()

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
        stamp = now()
        with self.transaction() as db:
            db.execute(
                """INSERT INTO backups(backup_id,app_id,backend,path,version,consistency,status,created_at,verified_at,manifest_json)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(backup_id) DO UPDATE SET status=excluded.status,verified_at=excluded.verified_at,manifest_json=excluded.manifest_json""",
                (
                    backup_id,
                    app_id,
                    backend,
                    path,
                    version,
                    consistency,
                    status,
                    stamp,
                    stamp if verified else None,
                    json.dumps(manifest, sort_keys=True),
                ),
            )
            if status == "succeeded":
                db.execute(
                    "UPDATE applications SET last_backup=?,last_backup_path=?,last_backup_id=? WHERE app_id=?",
                    (stamp, path, backup_id, app_id),
                )

    def begin_restore(self, app_id: str, source: str, safety_backup_id: str | None = None) -> str:
        restore_id = f"restore-{uuid.uuid4().hex}"
        self.db.execute(
            "INSERT INTO restores(restore_id,app_id,source,status,started_at,safety_backup_id) VALUES(?,?,?,?,?,?)",
            (restore_id, app_id, source, "running", now(), safety_backup_id),
        )
        self.db.commit()
        return restore_id

    def finish_restore(self, restore_id: str, status: str, detail: str = "", rollback_status: str | None = None) -> None:
        row = self.db.execute("SELECT app_id,source FROM restores WHERE restore_id=?", (restore_id,)).fetchone()
        with self.transaction() as db:
            db.execute(
                "UPDATE restores SET status=?,finished_at=?,detail=?,rollback_status=? WHERE restore_id=?",
                (status, now(), detail, rollback_status, restore_id),
            )
            if row and status == "succeeded":
                db.execute(
                    "UPDATE applications SET last_restore=?,last_restore_source=? WHERE app_id=?",
                    (now(), row["source"], row["app_id"]),
                )

    def nas(self) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM nas_state WHERE singleton=1").fetchone()
        if row is None:
            return {"available": False, "stopped_apps": []}
        result = dict(row)
        result["available"] = bool(result["available"])
        result["stopped_apps"] = json.loads(result.pop("stopped_apps_json") or "[]")
        return result

    def update_nas(self, available: bool, stopped_apps: list[str], detail: str = "") -> bool:
        current = self.nas()
        changed = current["available"] != available
        stamp = now()
        with self.transaction() as db:
            db.execute(
                "UPDATE nas_state SET available=?,checked_at=?,last_change=CASE WHEN ? THEN ? ELSE last_change END,stopped_apps_json=? WHERE singleton=1",
                (int(available), stamp, int(changed), stamp, json.dumps(stopped_apps)),
            )
            if changed:
                db.execute(
                    "INSERT INTO nas_events(occurred_at,available,detail) VALUES(?,?,?)",
                    (stamp, int(available), detail),
                )
        return changed

    def backup_repository(self, repository: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM backup_repositories WHERE repository=?", (repository,)).fetchone()
        return dict(row) if row else None

    def record_backup_repository(
        self,
        repository: str,
        *,
        backend: str,
        repository_id: str,
        mountpoint: str = "",
        filesystem: str = "",
    ) -> None:
        stamp = now()
        self.db.execute(
            """INSERT INTO backup_repositories(repository,backend,repository_id,mountpoint,filesystem,created_at,verified_at)
            VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(repository) DO UPDATE SET
                backend=excluded.backend,repository_id=excluded.repository_id,mountpoint=excluded.mountpoint,
                filesystem=excluded.filesystem,verified_at=excluded.verified_at""",
            (repository, backend, repository_id, mountpoint, filesystem, stamp, stamp),
        )
        self.db.commit()

    def managed_dns(self) -> dict[str, dict[str, Any]]:
        return {row["domain"]: dict(row) for row in self.db.execute("SELECT * FROM managed_dns")}

    def restore_managed_dns(self, snapshot: dict[str, dict[str, Any]]) -> None:
        with self.transaction() as db:
            db.execute("DELETE FROM managed_dns")
            db.executemany(
                "INSERT INTO managed_dns(domain,app_id,address,updated_at) VALUES(?,?,?,?)",
                (
                    (domain, str(item["app_id"]), str(item["address"]), str(item.get("updated_at") or now()))
                    for domain, item in snapshot.items()
                ),
            )

    def set_managed_dns(self, domain: str, app_id: str, address: str) -> None:
        self.db.execute(
            "INSERT INTO managed_dns(domain,app_id,address,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(domain) DO UPDATE SET app_id=excluded.app_id,address=excluded.address,updated_at=excluded.updated_at",
            (domain, app_id, address, now()),
        )
        self.db.commit()

    def remove_managed_dns(self, domain: str) -> None:
        self.db.execute("DELETE FROM managed_dns WHERE domain=?", (domain,))
        self.db.commit()

    def managed_proxy_hosts(self) -> dict[str, dict[str, Any]]:
        return {row["app_id"]: dict(row) for row in self.db.execute("SELECT * FROM managed_proxy_hosts")}

    def restore_managed_proxy_hosts(self, snapshot: dict[str, dict[str, Any]]) -> None:
        with self.transaction() as db:
            db.execute("DELETE FROM managed_proxy_hosts")
            db.executemany(
                "INSERT INTO managed_proxy_hosts(app_id,domain,remote_id,certificate_id,updated_at) VALUES(?,?,?,?,?)",
                (
                    (
                        app_id,
                        str(item["domain"]),
                        item.get("remote_id"),
                        item.get("certificate_id"),
                        str(item.get("updated_at") or now()),
                    )
                    for app_id, item in snapshot.items()
                ),
            )

    def set_managed_proxy(self, app_id: str, domain: str, remote_id: int | None, certificate_id: int | None) -> None:
        self.db.execute(
            "INSERT INTO managed_proxy_hosts(app_id,domain,remote_id,certificate_id,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(app_id) DO UPDATE SET domain=excluded.domain,remote_id=excluded.remote_id,certificate_id=excluded.certificate_id,updated_at=excluded.updated_at",
            (app_id, domain, remote_id, certificate_id, now()),
        )
        self.db.commit()

    def remove_managed_proxy(self, app_id: str) -> None:
        self.db.execute("DELETE FROM managed_proxy_hosts WHERE app_id=?", (app_id,))
        self.db.commit()
