from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from . import __version__
from .catalog import Catalog
from .config import ConfigStore
from .context import AppContext
from .db import StateStore
from .locks import file_lock
from .logging import configure_logging
from .operations.backup import BackupManager
from .operations.health import HealthChecker
from .operations.hooks import HookExecutor
from .operations.restore import RestoreManager
from .runner import CommandRunner
from .services import DockerService, SecretStore
from .storage import StorageManager
from .ui import Ui
from .versions import VersionLockStore


@dataclass(frozen=True, slots=True)
class RuntimeServices:
    storage: StorageManager
    hooks: HookExecutor
    health: HealthChecker
    backup: BackupManager
    restore: RestoreManager


class Runtime:
    """Grafo de servicios de una ejecución.

    La configuración es una instantánea. ``reload`` sustituye de forma conjunta todos
    los servicios que dependen de ella, evitando referencias mutadas parcialmente.
    """

    def __init__(self, context: AppContext, ui: Ui) -> None:
        self.context = context
        self.ui = ui
        context.paths.prepare()
        self.logger = configure_logging(
            context.paths.logs_dir,
            verbose=context.verbose,
            json_only=context.output_json,
        )
        self.runner = CommandRunner(dry_run=context.dry_run, logger=self.logger)
        self.config_store = ConfigStore(context.paths.config_file, context.paths.user, context.paths.home)
        self.config = self.config_store.load()
        self.catalog = Catalog(context.source_root / "apps").load()
        self._ensure_app_defaults()
        self.version_lock = VersionLockStore(context.paths.versions_lock, __version__)
        self.lock_data = self.version_lock.load()
        self.state = StateStore(context.paths.state_db, context.paths.legacy_state_file).open()
        self.docker = DockerService(self.runner, self.logger)
        self.secrets = SecretStore(context.paths.secrets_dir)
        self._services = self._build_services(self.config)

    def _build_services(self, config: dict[str, Any]) -> RuntimeServices:
        storage = StorageManager(self.context, config, self.runner, self.logger)
        hooks = HookExecutor(self.context, config, self.catalog, self.runner, self.logger)
        health = HealthChecker(self.catalog, self.docker, hooks, self.state, config)
        backup = BackupManager(
            self.context,
            config,
            self.catalog,
            self.state,
            hooks,
            self.docker,
            self.runner,
            storage,
            self.logger,
        )
        restore = RestoreManager(
            self.context,
            config,
            self.catalog,
            self.state,
            backup,
            hooks,
            health,
            self.docker,
            storage,
            self.logger,
        )
        return RuntimeServices(storage, hooks, health, backup, restore)

    @property
    def storage(self) -> StorageManager:
        return self._services.storage

    @property
    def hooks(self) -> HookExecutor:
        return self._services.hooks

    @property
    def health(self) -> HealthChecker:
        return self._services.health

    @property
    def backup(self) -> BackupManager:
        return self._services.backup

    @property
    def restore(self) -> RestoreManager:
        return self._services.restore

    def close(self) -> None:
        self.state.close()

    def reload(self) -> None:
        config = self.config_store.load()
        self.lock_data = self.version_lock.load()
        self.config = config
        self._services = self._build_services(config)

    def refresh_config(self) -> None:
        """Alias compatible con versiones anteriores."""
        self.reload()

    def _ensure_app_defaults(self) -> None:
        changed = False
        data = self.config
        apps = data.setdefault("apps", {})
        for app_id, module in self.catalog.active().items():
            if app_id not in apps:
                apps[app_id] = {
                    "selected": False,
                    "version": module.versions.recommended,
                    "domain": "",
                    "access": module.proxy.default_access if module.proxy.enabled else "none",
                    "uses_nas": False,
                    "storage_paths": {},
                    "features": [],
                }
                changed = True
            else:
                item = apps[app_id]
                defaults = {
                    "version": module.versions.recommended,
                    "domain": "",
                    "access": module.proxy.default_access if module.proxy.enabled else "none",
                    "uses_nas": False,
                    "storage_paths": {},
                    "features": [],
                }
                for key, value in defaults.items():
                    if key not in item:
                        item[key] = value
                        changed = True
        if changed:
            self.config_store.save(data)
            self.config = data

    def maintenance(self, timeout: float = 1800) -> AbstractContextManager[None]:
        return file_lock(self.context.paths.locks_dir / "maintenance.lock", timeout=timeout)
