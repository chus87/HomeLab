from __future__ import annotations

from contextlib import AbstractContextManager
from functools import cached_property

from . import __version__
from .catalog import Catalog
from .config import ConfigStore
from .context import AppContext
from .db import StateStore
from .locks import file_lock
from .logging import configure_logging
from .models import HomelabSettings
from .operations.backup import BackupManager
from .operations.health import HealthChecker
from .operations.hooks import HookExecutor
from .operations.restore import RestoreManager
from .models.configuration import settings_from_json, settings_to_json
from .runner import CommandRunner
from .service_factory import RuntimeServices, build_runtime_services
from .services import DockerService, SecretStore
from .storage import StorageManager
from .types import JsonObject
from .ui import Ui
from .versions import VersionLockStore
from .application import HomelabApplication


class Runtime:
    """Grafo perezoso construido desde una única configuración inmutable."""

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
        initial_config = self._ensure_app_defaults(self.config_store.load())
        self._settings = settings_from_json(initial_config)

    @cached_property
    def catalog(self) -> Catalog:
        return Catalog(self.context.source_root / "apps").load()

    @cached_property
    def version_lock(self) -> VersionLockStore:
        store = VersionLockStore(self.context.paths.versions_lock, __version__)
        store.load()
        return store

    @property
    def lock_data(self) -> JsonObject:
        return self.version_lock.data

    @lock_data.setter
    def lock_data(self, value: JsonObject) -> None:
        self.version_lock.data = value

    @cached_property
    def state(self) -> StateStore:
        return StateStore(self.context.paths.state_db, self.context.paths.legacy_state_file).open()

    @cached_property
    def docker(self) -> DockerService:
        return DockerService(self.runner, self.logger)

    @cached_property
    def secrets(self) -> SecretStore:
        return SecretStore(self.context.paths.secrets_dir)

    @property
    def config(self) -> JsonObject:
        """Copia JSON para adaptadores heredados; nunca expone estado mutable interno."""
        return settings_to_json(self._settings)

    @property
    def settings(self) -> HomelabSettings:
        return self._settings

    @cached_property
    def _services(self) -> RuntimeServices:
        return build_runtime_services(
            self.context,
            self._settings,
            self.catalog,
            self.state,
            self.runner,
            self.docker,
            self.logger,
        )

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

    @cached_property
    def application(self) -> HomelabApplication:
        from .composition import build_application

        return build_application(self)

    def close(self) -> None:
        state = self.__dict__.get("state")
        if isinstance(state, StateStore):
            state.close()

    def reload(self) -> None:
        self._settings = settings_from_json(self._ensure_app_defaults(self.config_store.load()))
        if "version_lock" in self.__dict__:
            self.version_lock.load()
        self.__dict__.pop("_services", None)
        self.__dict__.pop("application", None)

    def _ensure_app_defaults(self, config: JsonObject) -> JsonObject:
        raw_apps = config.setdefault("apps", {})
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
            self.config_store.save(config)
        return config

    def maintenance(self, timeout: float = 1800) -> AbstractContextManager[None]:
        return file_lock(self.context.paths.locks_dir / "maintenance.lock", timeout=timeout)
