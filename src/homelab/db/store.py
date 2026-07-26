from __future__ import annotations

import json
import os
import socket
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from ..errors import ConfigurationError
from ..models import (
    BackupRecord,
    InstalledApplication,
    ManagedDnsRecord,
    ManagedProxyHost,
    NasState,
    OperationRecord,
    OperationStep,
    ResticRepositoryRecord,
)
from ..types import JsonObject
from .connection import open_database
from .repositories import (
    ApplicationsRepository,
    BackupsRepository,
    DomainsRepository,
    NasRepository,
    OperationsRepository,
    ResticRepositories,
    current_boot_id,
)
from .unit_of_work import TransactionManager, UnitOfWork



@dataclass(frozen=True, slots=True)
class RepositoryBundle:
    applications: ApplicationsRepository
    operations: OperationsRepository
    backups: BackupsRepository
    domains: DomainsRepository
    nas: NasRepository
    restic: ResticRepositories


def now() -> str:
    return datetime.now().astimezone().isoformat()


class StateStore:
    """Fachada compatible sobre repositorios SQLite especializados.

    La capa de aplicación conserva los métodos históricos mientras que el núcleo
    de persistencia devuelve modelos tipados mediante los métodos ``*_record``.
    """

    def __init__(self, path: Path, legacy_state: Path | None = None) -> None:
        self.path = path
        self.legacy_state = legacy_state
        self.connection: sqlite3.Connection | None = None
        self.boot_id = current_boot_id()
        self.hostname = socket.gethostname()
        self._applications: ApplicationsRepository | None = None
        self._operations: OperationsRepository | None = None
        self._backups: BackupsRepository | None = None
        self._domains: DomainsRepository | None = None
        self._nas: NasRepository | None = None
        self._restic: ResticRepositories | None = None
        self._transactions: TransactionManager | None = None

    def open(self) -> StateStore:
        self.connection = open_database(self.path)
        self._transactions = TransactionManager.for_connection(self.connection)
        self._applications = ApplicationsRepository(self.connection, now, self._transactions)
        self._operations = OperationsRepository(
            self.connection,
            now,
            boot_id=self.boot_id,
            hostname=self.hostname,
            transactions=self._transactions,
        )
        self._backups = BackupsRepository(self.connection, now, self._transactions)
        self._domains = DomainsRepository(self.connection, now, self._transactions)
        self._nas = NasRepository(self.connection, now, self._transactions)
        self._restic = ResticRepositories(self.connection, now, self._transactions)
        self._import_legacy_once()
        self.operations_repository.mark_abandoned()
        return self

    def close(self) -> None:
        if self.connection is not None:
            TransactionManager.release(self.connection)
            self.connection.close()
        self.connection = None
        self._transactions = None
        self._applications = None
        self._operations = None
        self._backups = None
        self._domains = None
        self._nas = None
        self._restic = None

    def __enter__(self) -> StateStore:
        return self.open()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    @property
    def db(self) -> sqlite3.Connection:
        if self.connection is None:
            raise RuntimeError("StateStore no está abierto")
        return self.connection

    @property
    def applications_repository(self) -> ApplicationsRepository:
        if self._applications is None:
            raise RuntimeError("StateStore no está abierto")
        return self._applications

    @property
    def operations_repository(self) -> OperationsRepository:
        if self._operations is None:
            raise RuntimeError("StateStore no está abierto")
        return self._operations

    @property
    def backups_repository(self) -> BackupsRepository:
        if self._backups is None:
            raise RuntimeError("StateStore no está abierto")
        return self._backups

    @property
    def domains_repository(self) -> DomainsRepository:
        if self._domains is None:
            raise RuntimeError("StateStore no está abierto")
        return self._domains

    @property
    def nas_repository(self) -> NasRepository:
        if self._nas is None:
            raise RuntimeError("StateStore no está abierto")
        return self._nas

    @property
    def restic_repository(self) -> ResticRepositories:
        if self._restic is None:
            raise RuntimeError("StateStore no está abierto")
        return self._restic

    @property
    def repositories(self) -> RepositoryBundle:
        """Typed repository boundary for new application services.

        The dictionary-oriented methods below remain as compatibility adapters
        and should not be used by new domain code.
        """
        return RepositoryBundle(
            applications=self.applications_repository,
            operations=self.operations_repository,
            backups=self.backups_repository,
            domains=self.domains_repository,
            nas=self.nas_repository,
            restic=self.restic_repository,
        )

    def unit_of_work(self, *, immediate: bool = True) -> UnitOfWork:
        if self._transactions is None:
            raise RuntimeError("StateStore no está abierto")
        return UnitOfWork(self._transactions, immediate=immediate)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Compatibilidad: confirma automáticamente la transacción al salir."""
        with self.unit_of_work() as uow:
            yield uow.connection
            uow.commit()

    def get_metadata(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row else default

    def set_metadata(self, key: str, value: str) -> None:
        with self.unit_of_work() as uow:
            self.db.execute(
                "INSERT INTO metadata(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            uow.commit()

    def _read_legacy_state(self) -> JsonObject:
        assert self.legacy_state is not None
        try:
            loaded: object = json.loads(self.legacy_state.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            raise ConfigurationError(f"No se pudo importar {self.legacy_state}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigurationError(f"El estado heredado {self.legacy_state} no contiene un objeto JSON")
        return cast(JsonObject, loaded)

    def _import_legacy_once(self) -> None:
        if self.get_metadata("legacy_v31_imported") == "1":
            return
        if not self.legacy_state or not self.legacy_state.exists():
            self.set_metadata("legacy_v31_imported", "1")
            return

        data = self._read_legacy_state()
        backup = self.legacy_state.with_name(f"{self.legacy_state.name}.v31-backup")
        if not backup.exists():
            backup.write_bytes(self.legacy_state.read_bytes())
            os.chmod(backup, 0o600)

        installed = data.get("installed", {})
        nas = data.get("nas", {})
        with self.transaction() as db:
            if isinstance(installed, Mapping):
                for app_id, raw_item in installed.items():
                    if not isinstance(raw_item, Mapping):
                        continue
                    item = cast(Mapping[str, object], raw_item)
                    db.execute(
                        """INSERT INTO applications(
                            app_id,version,enabled,uses_nas,module_schema,module_checksum,storage_json,
                            image_lock_json,installed_at,updated_at,last_backup,last_backup_path,last_backup_id,
                            last_restore,last_restore_source,last_restore_version
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(app_id) DO NOTHING""",
                        (
                            str(app_id),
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
            if isinstance(nas, Mapping):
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

    def mark_abandoned_operations(self) -> None:
        self.operations_repository.mark_abandoned()

    # Aplicaciones ---------------------------------------------------------
    def installed_application(self, app_id: str) -> InstalledApplication | None:
        return self.applications_repository.get(app_id)

    def installed_applications(self) -> tuple[InstalledApplication, ...]:
        return self.applications_repository.list()

    def application(self, app_id: str) -> JsonObject | None:
        record = self.installed_application(app_id)
        return record.to_mapping() if record else None

    def applications(self) -> dict[str, JsonObject]:
        return {record.app_id: record.to_mapping() for record in self.installed_applications()}

    def upsert_application(
        self,
        app_id: str,
        *,
        version: str,
        enabled: bool,
        uses_nas: bool,
        module_schema: int,
        module_checksum: str,
        storage_paths: Mapping[str, str],
        image_lock: list[JsonObject],
    ) -> None:
        self.applications_repository.upsert(
            app_id,
            version=version,
            enabled=enabled,
            uses_nas=uses_nas,
            module_schema=module_schema,
            module_checksum=module_checksum,
            storage_paths=storage_paths,
            image_lock=image_lock,
        )

    def set_application_enabled(self, app_id: str, enabled: bool) -> None:
        self.applications_repository.set_enabled(app_id, enabled)

    def restore_application(self, app_id: str, snapshot: Mapping[str, object] | None) -> None:
        self.applications_repository.restore(app_id, snapshot)

    # Operaciones ----------------------------------------------------------
    def begin_operation(
        self,
        command: str,
        *,
        plan: Mapping[str, object] | None = None,
        parent_operation_id: str | None = None,
        retry_of: str | None = None,
    ) -> str:
        return self.operations_repository.begin(
            command,
            plan=plan,
            parent_operation_id=parent_operation_id,
            retry_of=retry_of,
        )

    def heartbeat_operation(self, operation_id: str) -> None:
        self.operations_repository.heartbeat(operation_id)

    def step(self, operation_id: str, app_id: str, step: str, status: str, detail: str = "") -> None:
        self.operations_repository.step(operation_id, app_id, step, status, detail)

    def finish_operation(
        self,
        operation_id: str,
        status: str,
        *,
        error_type: str | None = None,
        error_message: str | None = None,
        rollback_status: str | None = None,
    ) -> None:
        self.operations_repository.finish(
            operation_id,
            status,
            error_type=error_type,
            error_message=error_message,
            rollback_status=rollback_status,
        )

    def operation(self, operation_id: str) -> OperationRecord | None:
        return self.operations_repository.get(operation_id)

    def operations(self, *, limit: int = 20, command: str | None = None) -> list[OperationRecord]:
        return self.operations_repository.list(limit=limit, command=command)

    def operation_steps(self, operation_id: str) -> list[OperationStep]:
        return self.operations_repository.steps(operation_id)

    def completed_operation_apps(self, operation_id: str) -> set[str]:
        return self.operations_repository.completed_apps(operation_id)

    def operation_step_detail(self, operation_id: str, app_id: str, step: str) -> str | None:
        return self.operations_repository.step_detail(operation_id, app_id, step)

    def resumable_operation_record(self, command: str = "apply") -> OperationRecord | None:
        return self.operations_repository.resumable(command)

    def resumable_operation(self, command: str = "apply") -> JsonObject | None:
        record = self.resumable_operation_record(command)
        return cast(JsonObject, record.as_dict()) if record else None

    def mark_operation_rolled_back(self, operation_id: str, rollback_operation_id: str) -> None:
        self.operations_repository.mark_rolled_back(operation_id, rollback_operation_id)

    # Backups y restauraciones --------------------------------------------
    def backup_record(self, backup_id: str) -> BackupRecord | None:
        return self.backups_repository.get(backup_id)

    def backup(self, backup_id: str) -> JsonObject | None:
        record = self.backup_record(backup_id)
        return record.to_mapping() if record else None

    def record_health(
        self,
        app_id: str,
        strategy: str,
        status: str,
        duration_ms: int,
        attempts: int,
        detail: str = "",
    ) -> None:
        self.backups_repository.record_health(app_id, strategy, status, duration_ms, attempts, detail)

    def record_backup(
        self,
        backup_id: str,
        app_id: str,
        backend: str,
        path: str,
        version: str,
        consistency: str,
        status: str,
        manifest: Mapping[str, object],
        verified: bool = False,
    ) -> None:
        self.backups_repository.record(
            backup_id,
            app_id,
            backend,
            path,
            version,
            consistency,
            status,
            manifest,
            verified,
        )

    def begin_restore(self, app_id: str, source: str, safety_backup_id: str | None = None) -> str:
        return self.backups_repository.begin_restore(app_id, source, safety_backup_id)

    def finish_restore(
        self,
        restore_id: str,
        status: str,
        detail: str = "",
        rollback_status: str | None = None,
    ) -> None:
        self.backups_repository.finish_restore(restore_id, status, detail, rollback_status)

    # NAS ------------------------------------------------------------------
    def nas_record(self) -> NasState:
        return self.nas_repository.get()

    def nas(self) -> JsonObject:
        return self.nas_record().to_mapping()

    def update_nas(self, available: bool, stopped_apps: Sequence[str], detail: str = "") -> bool:
        return self.nas_repository.update(available, stopped_apps, detail)

    # Restic ---------------------------------------------------------------
    def restic_repository_record(self, repository: str) -> ResticRepositoryRecord | None:
        return self.restic_repository.get(repository)

    def backup_repository(self, repository: str) -> JsonObject | None:
        record = self.restic_repository_record(repository)
        return record.to_mapping() if record else None

    def record_backup_repository(
        self,
        repository: str,
        *,
        backend: str,
        repository_id: str,
        mountpoint: str = "",
        filesystem: str = "",
    ) -> None:
        self.restic_repository.record(
            repository,
            backend=backend,
            repository_id=repository_id,
            mountpoint=mountpoint,
            filesystem=filesystem,
        )

    # DNS y Proxy Hosts ----------------------------------------------------
    def managed_dns_records(self) -> tuple[ManagedDnsRecord, ...]:
        return self.domains_repository.dns()

    def managed_dns(self) -> dict[str, JsonObject]:
        return {record.domain: record.to_mapping() for record in self.managed_dns_records()}

    def restore_managed_dns(self, snapshot: Mapping[str, Mapping[str, object]]) -> None:
        self.domains_repository.restore_dns(snapshot)

    def set_managed_dns(self, domain: str, app_id: str, address: str) -> None:
        self.domains_repository.set_dns(domain, app_id, address)

    def remove_managed_dns(self, domain: str) -> None:
        self.domains_repository.remove_dns(domain)

    def managed_proxy_host_records(self) -> tuple[ManagedProxyHost, ...]:
        return self.domains_repository.proxy_hosts()

    def managed_proxy_hosts(self) -> dict[str, JsonObject]:
        return {record.app_id: record.to_mapping() for record in self.managed_proxy_host_records()}

    def restore_managed_proxy_hosts(self, snapshot: Mapping[str, Mapping[str, object]]) -> None:
        self.domains_repository.restore_proxy_hosts(snapshot)

    def set_managed_proxy(
        self,
        app_id: str,
        domain: str,
        remote_id: int | None,
        certificate_id: int | None,
    ) -> None:
        self.domains_repository.set_proxy(app_id, domain, remote_id, certificate_id)

    def remove_managed_proxy(self, app_id: str) -> None:
        self.domains_repository.remove_proxy(app_id)


__all__ = ["RepositoryBundle", "StateStore", "current_boot_id", "now", "process_alive"]
