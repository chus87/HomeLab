from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..catalog import Catalog
from ..context import AppContext
from ..db import StateStore
from ..errors import RestoreError, RollbackError
from ..locks import file_lock
from ..services import DockerService
from ..storage import StorageManager
from .backup import BackupManager
from .health import HealthChecker
from .hooks import HookExecutor


class RestoreManager:
    def __init__(
        self,
        context: AppContext,
        config: dict[str, Any],
        catalog: Catalog,
        state: StateStore,
        backup: BackupManager,
        hooks: HookExecutor,
        health: HealthChecker,
        docker: DockerService,
        storage: StorageManager,
        logger=None,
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
        module = self.catalog.get(app_id)
        if not module.restore.get("supported"):
            raise RestoreError(f"{app_id} no permite restauración automática")
        installed = self.state.application(app_id)
        if not installed:
            raise RestoreError(f"{app_id} no está instalado")
        lock_path = self.context.paths.locks_dir / f"restore-{app_id}.lock"
        with file_lock(lock_path, timeout=30):
            materialized_root = Path(tempfile.mkdtemp(prefix=f"restore-{app_id}-", dir=self.context.paths.state_dir))
            payload: Path | None = None
            snapshot_root: Path | None = None
            safety: dict[str, Any] | None = None
            restore_id: str | None = None
            try:
                payload, snapshot_root = self.backup.materialize(source, materialized_root)
                manifest = self.backup.verify(payload)
                if manifest.get("application") != app_id:
                    raise RestoreError(f"El backup pertenece a {manifest.get('application')}, no a {app_id}")
                if verify_only:
                    return
                self.storage.validate_installed_paths(installed["storage_paths"], require_write=True)
                safety = self.backup.create(app_id, reason="pre-restore", retention=False)
                restore_id = self.state.begin_restore(app_id, source, safety["backup_id"])
                app_dir = Path(self.config["local_root"]) / app_id
                storage_paths = installed["storage_paths"]
                self.hooks.run(
                    app_id,
                    "restore",
                    version=installed["version"],
                    app_dir=app_dir,
                    storage_paths=storage_paths,
                    timeout=86400,
                    restore_source=payload,
                    restore_snapshot_root=snapshot_root,
                )
                self.health.wait(app_id, app_dir, installed["version"], storage_paths)
                self.state.finish_restore(restore_id, "succeeded")
            except Exception as exc:
                rollback_status = None
                if restore_id and safety:
                    try:
                        rollback_payload, rollback_snapshot = self.backup.materialize(safety["path"], materialized_root / "rollback")
                        app_dir = Path(self.config["local_root"]) / app_id
                        self.hooks.run(
                            app_id,
                            "restore",
                            version=installed["version"],
                            app_dir=app_dir,
                            storage_paths=installed["storage_paths"],
                            timeout=86400,
                            restore_source=rollback_payload,
                            restore_snapshot_root=rollback_snapshot,
                        )
                        self.health.wait(app_id, app_dir, installed["version"], installed["storage_paths"])
                        rollback_status = "succeeded"
                    except Exception as rollback_exc:
                        rollback_status = "failed"
                        self.state.finish_restore(restore_id, "failed", f"{exc}; rollback: {rollback_exc}", rollback_status)
                        raise RollbackError(f"Falló la restauración y también el rollback: {rollback_exc}") from rollback_exc
                if restore_id:
                    self.state.finish_restore(restore_id, "failed", str(exc), rollback_status)
                raise RestoreError(f"Falló la restauración de {app_id}: {exc}") from exc
            finally:
                shutil.rmtree(materialized_root, ignore_errors=True)
