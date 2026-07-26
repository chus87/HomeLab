from __future__ import annotations

import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..catalog import Catalog
from ..context import AppContext
from ..db import StateStore
from ..errors import RestoreError, RollbackError
from ..locks import file_lock
from ..models import InstalledApplication
from ..services import DockerService
from ..storage import StorageManager
from ..types import JsonObject
from .backup import BackupManager
from .health import HealthChecker
from .hooks import HookExecutor


@dataclass(slots=True)
class _RestoreTransaction:
    app_id: str
    source: str
    installed: InstalledApplication
    materialized_root: Path
    payload: Path | None = None
    snapshot_root: Path | None = None
    safety: JsonObject | None = None
    restore_id: str | None = None


class RestoreManager:
    def __init__(
        self,
        context: AppContext,
        config: JsonObject,
        catalog: Catalog,
        state: StateStore,
        backup: BackupManager,
        hooks: HookExecutor,
        health: HealthChecker,
        docker: DockerService,
        storage: StorageManager,
        logger: logging.Logger | None = None,
    ) -> None:
        self.context = context
        self.config = config
        self.catalog = catalog
        self.state = state
        self.backup = backup
        self.hooks = hooks
        self.health = health
        self.docker = docker
        self.storage = storage
        self.logger = logger

    def restore(self, app_id: str, source: str, *, verify_only: bool = False) -> None:
        transaction = self._prepare_transaction(app_id, source)
        lock_path = self.context.paths.locks_dir / f"restore-{app_id}.lock"
        with file_lock(lock_path, timeout=30):
            try:
                self._materialize_and_verify(transaction)
                if verify_only:
                    return
                self._execute_restore(transaction)
            except BaseException as primary_error:
                self._handle_failure(transaction, primary_error)
            finally:
                shutil.rmtree(transaction.materialized_root, ignore_errors=True)

    def _prepare_transaction(self, app_id: str, source: str) -> _RestoreTransaction:
        module = self.catalog.get(app_id)
        if not module.restore.supported:
            raise RestoreError(f"{app_id} no permite restauración automática")
        installed = self.state.installed_application(app_id)
        if not installed:
            raise RestoreError(f"{app_id} no está instalado")
        materialized_root = Path(
            tempfile.mkdtemp(prefix=f"restore-{app_id}-", dir=self.context.paths.state_dir)
        )
        return _RestoreTransaction(app_id, source, installed, materialized_root)

    def _materialize_and_verify(self, transaction: _RestoreTransaction) -> None:
        transaction.payload, transaction.snapshot_root = self.backup.materialize(
            transaction.source, transaction.materialized_root
        )
        manifest = self.backup.verify(transaction.payload)
        if manifest.get("application") != transaction.app_id:
            raise RestoreError(
                f"El backup pertenece a {manifest.get('application')}, no a {transaction.app_id}"
            )

    def _execute_restore(self, transaction: _RestoreTransaction) -> None:
        installed = transaction.installed
        self.storage.validate_installed_paths(installed.storage_paths, require_write=True)
        transaction.safety = self.backup.create(
            transaction.app_id, reason="pre-restore", retention=False
        )
        transaction.restore_id = self.state.begin_restore(
            transaction.app_id,
            transaction.source,
            transaction.safety["backup_id"],
        )
        self._run_restore_hook(
            transaction,
            transaction.payload,
            transaction.snapshot_root,
        )
        self.state.finish_restore(transaction.restore_id, "succeeded")

    def _run_restore_hook(
        self,
        transaction: _RestoreTransaction,
        payload: Path | None,
        snapshot_root: Path | None,
    ) -> None:
        installed = transaction.installed
        app_dir = Path(self.config["local_root"]) / transaction.app_id
        self.hooks.run(
            transaction.app_id,
            "restore",
            version=installed.version,
            app_dir=app_dir,
            storage_paths=dict(installed.storage_paths),
            timeout=86400,
            restore_source=payload,
            restore_snapshot_root=snapshot_root,
        )
        self.health.wait(
            transaction.app_id,
            app_dir,
            installed.version,
            dict(installed.storage_paths),
        )

    def _rollback(self, transaction: _RestoreTransaction) -> None:
        assert transaction.safety is not None
        rollback_payload, rollback_snapshot = self.backup.materialize(
            transaction.safety["path"], transaction.materialized_root / "rollback"
        )
        self._run_restore_hook(transaction, rollback_payload, rollback_snapshot)

    def _handle_failure(
        self,
        transaction: _RestoreTransaction,
        primary_error: BaseException,
    ) -> None:
        rollback_status: str | None = None
        if transaction.restore_id and transaction.safety:
            try:
                self._rollback(transaction)
                rollback_status = "succeeded"
            except BaseException as rollback_error:
                rollback_status = "failed"
                self.state.finish_restore(
                    transaction.restore_id,
                    "failed",
                    f"{primary_error}; rollback: {rollback_error}",
                    rollback_status,
                )
                raise RollbackError(
                    f"Falló la restauración y también el rollback: {rollback_error}",
                    primary_error=primary_error,
                    rollback_error=rollback_error,
                ) from rollback_error
        if transaction.restore_id:
            self.state.finish_restore(
                transaction.restore_id,
                "failed",
                str(primary_error),
                rollback_status,
            )
        if isinstance(primary_error, Exception):
            raise RestoreError(
                f"Falló la restauración de {transaction.app_id}: {primary_error}"
            ) from primary_error
        raise primary_error
