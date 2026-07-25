from __future__ import annotations

from contextlib import AbstractContextManager
from copy import deepcopy
from dataclasses import dataclass

from . import __version__
from .catalog import Catalog
from .config import ConfigStore
from .context import AppContext
from .db import StateStore
from .locks import file_lock
from .logging import configure_logging
from .models import HomelabSettings
from .models.configuration import settings_from_json
from .operations.backup import BackupManager
from .operations.health import HealthChecker
from .operations.hooks import HookExecutor
from .operations.restore import RestoreManager
from .runner import CommandRunner
from .services import DockerService, SecretStore
from .storage import StorageManager
from .types import JsonObject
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
    """Grafo de servicios construido sobre una única instantánea de configuración.

    Cada recarga reemplaza atómicamente la instantánea y todos los servicios que
    dependen de ella. Ningún servicio se parchea modificando atributos internos.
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
        initial_config = self.config_store.load()
        self.catalog = Catalog(context.source_root / "apps").load()
        self._config = self._ensure_app_defaults(initial_config)
        self._settings = settings_from_json(self._config)
        self.version_lock = VersionLockStore(context.paths.versions_lock, __version__)
        self.lock_data = self.version_lock.load()
        self.state = StateStore(context.paths.state_db, context.paths.legacy_state_file).open()
        self.docker = DockerService(self.runner, self.logger)
        self.secrets = SecretStore(context.paths.secrets_dir)
        self._services = self._build_services(self._config)

    @property
    def config(self) -> JsonObject:
        """Instantánea JSON compatible para adaptadores todavía no migrados."""
        return self._config

    @property
    def settings(self) -> HomelabSettings:
        return self._settings

    def _build_services(self, config: JsonObject) -> RuntimeServices:
        snapshot = deepcopy(config)
        storage = StorageManager(self.context, deepcopy(snapshot), self.runner, self.logger)
        hooks = HookExecutor(self.context, deepcopy(snapshot), self.catalog, self.runner, self.logger)
        health = HealthChecker(self.catalog, self.docker, hooks, self.state, deepcopy(snapshot))
        backup = BackupManager(
            self.context,
            deepcopy(snapshot),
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
            deepcopy(snapshot),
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
        settings = settings_from_json(config)
        services = self._build_services(config)
        self._config = config
        self._settings = settings
        self._services = services

    def _ensure_app_defaults(self, config: JsonObject) -> JsonObject:
        data = deepcopy(config)
        raw_apps = data.setdefault("apps", {})
        if not isinstance(raw_apps, dict):
            raise RuntimeError("La configuración validada contiene apps inválido")
        changed = False
        for app_id, module in self.catalog.active().items():
            raw_item = raw_apps.get(app_id)
            if not isinstance(raw_item, dict):
                raw_apps[app_id] = {
                    "selected": False,
                    "version": module.versions.recommended,
                    "domain": "",
                    "access": module.proxy.default_access if module.proxy.enabled else "none",
                    "uses_nas": False,
                    "storage_paths": {},
                    "features": [],
                }
                changed = True
                continue
            defaults = {
                "version": module.versions.recommended,
                "domain": "",
                "access": module.proxy.default_access if module.proxy.enabled else "none",
                "uses_nas": False,
                "storage_paths": {},
                "features": [],
            }
            for key, value in defaults.items():
                if key not in raw_item:
                    raw_item[key] = value
                    changed = True
        if changed:
            self.config_store.save(data)
        return data

    def maintenance(self, timeout: float = 1800) -> AbstractContextManager[None]:
        return file_lock(self.context.paths.locks_dir / "maintenance.lock", timeout=timeout)
