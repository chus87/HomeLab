from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from ..catalog import Catalog
from ..models import InstalledApplication
from ..models.configuration import HomelabSettings
from ..types import JsonObject
from .catalog import CatalogUseCase


class ApplicationLifecycleExecutor(Protocol):
    def ensure_runtime(self) -> None: ...

    def pull(self, app_id: str, version: str) -> None: ...

    def start(self, app_id: str) -> None: ...

    def stop(self, app_id: str) -> None: ...


class LifecycleState(Protocol):
    def installed_application(self, app_id: str) -> InstalledApplication | None: ...

    def installed_applications(self) -> tuple[InstalledApplication, ...]: ...


class NasAvailability(Protocol):
    available: bool


class LifecycleStorage(Protocol):
    def nas_status(self) -> NasAvailability: ...


class LifecycleBackup(Protocol):
    def initialize_backend(self) -> JsonObject: ...

    def create(self, app_id: str) -> JsonObject: ...


class LifecycleRestore(Protocol):
    def restore(self, app_id: str, source: str, *, verify_only: bool = False) -> None: ...


class VersionSelector(Protocol):
    def selected(self, app_id: str, catalog: Catalog, config: JsonObject) -> str: ...


@dataclass(frozen=True, slots=True)
class StartResult:
    started: tuple[str, ...]
    skipped_nas: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BackupResult:
    initialized: JsonObject | None = None
    backups: tuple[tuple[str, JsonObject], ...] = ()


class LifecycleUseCase:
    """Orquesta mantenimiento sin depender de consola, UI o ``argparse``."""

    def __init__(
        self,
        *,
        catalog: Catalog,
        settings_provider: Callable[[], HomelabSettings],
        config_provider: Callable[[], JsonObject],
        state: LifecycleState,
        executor_factory: Callable[[], ApplicationLifecycleExecutor],
        version_selector: VersionSelector,
        storage: LifecycleStorage,
        backup: LifecycleBackup,
        restore: LifecycleRestore,
        maintenance: Callable[[float], AbstractContextManager[None]],
    ) -> None:
        self.catalog = catalog
        self.settings_provider = settings_provider
        self.config_provider = config_provider
        self.state = state
        self.executor_factory = executor_factory
        self.version_selector = version_selector
        self.storage = storage
        self.backup = backup
        self.restore_manager = restore
        self.maintenance = maintenance

    def _selected_ids(self) -> tuple[str, ...]:
        return CatalogUseCase(self.catalog).selected_ids(self.settings_provider())

    def pull(self) -> tuple[str, ...]:
        executor = self.executor_factory()
        executor.ensure_runtime()
        selected = self._selected_ids()
        config = self.config_provider()
        for app_id in selected:
            executor.pull(
                app_id,
                self.version_selector.selected(app_id, self.catalog, config),
            )
        return selected

    def start(self) -> StartResult:
        executor = self.executor_factory()
        executor.ensure_runtime()
        settings = self.settings_provider()
        nas_status = self.storage.nas_status() if settings.storage.active_backend == "nas" else None
        started: list[str] = []
        skipped: list[str] = []
        for app_id in self._selected_ids():
            installed = self.state.installed_application(app_id)
            if installed is None:
                continue
            if installed.uses_nas and nas_status is not None and not nas_status.available:
                skipped.append(app_id)
                continue
            executor.start(app_id)
            started.append(app_id)
        return StartResult(tuple(started), tuple(skipped))

    def stop(self) -> tuple[str, ...]:
        installed = [
            item.app_id
            for item in self.state.installed_applications()
            if item.enabled and item.app_id in self.catalog.modules
        ]
        ordered = tuple(reversed(self.catalog.topological_order(installed)))
        executor = self.executor_factory()
        for app_id in ordered:
            executor.stop(app_id)
        return ordered

    def backup_apps(self, app_id: str | None = None, *, initialize: bool = False) -> BackupResult:
        if initialize:
            with self.maintenance(600):
                return BackupResult(initialized=self.backup.initialize_backend())
        candidates = (
            (app_id,)
            if app_id
            else tuple(
                candidate
                for candidate in self._selected_ids()
                if self.state.installed_application(candidate) is not None
                and self.catalog.get(candidate).backup.supported
            )
        )
        results: list[tuple[str, JsonObject]] = []
        with self.maintenance(86400):
            for candidate in candidates:
                results.append((candidate, self.backup.create(candidate)))
        return BackupResult(backups=tuple(results))

    def restore(self, app_id: str, source: str, *, verify_only: bool = False) -> None:
        with self.maintenance(86400):
            self.restore_manager.restore(app_id, source, verify_only=verify_only)
