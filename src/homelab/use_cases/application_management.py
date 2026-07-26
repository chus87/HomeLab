from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..models.configuration import HomelabSettings
from .catalog import ApplicationSelectionResult, CatalogUseCase


@dataclass(frozen=True, slots=True)
class ApplicationChangeResult:
    settings: HomelabSettings
    selected_ids: tuple[str, ...]


class ApplicationManagementUseCase:
    """Persist catalog choices without exposing ConfigStore to UI adapters."""

    def __init__(
        self,
        catalog: CatalogUseCase,
        settings_provider: Callable[[], HomelabSettings],
        save_settings: Callable[[HomelabSettings], None],
        reload_runtime: Callable[[], None],
    ) -> None:
        self.catalog = catalog
        self.settings_provider = settings_provider
        self.save_settings = save_settings
        self.reload_runtime = reload_runtime

    def current(self) -> HomelabSettings:
        return self.settings_provider()

    def set_selected(self, app_ids: tuple[str, ...], *, selected: bool) -> ApplicationChangeResult:
        changed: ApplicationSelectionResult = self.catalog.set_selected(
            self.settings_provider(),
            app_ids=app_ids,
            selected=selected,
        )
        self._save(changed.settings)
        return ApplicationChangeResult(changed.settings, changed.selected_ids)

    def select_indexes(self, indexes: set[int]) -> ApplicationChangeResult:
        changed = self.catalog.select_indexes(self.settings_provider(), indexes=indexes)
        self._save(changed.settings)
        return ApplicationChangeResult(changed.settings, changed.selected_ids)

    def set_feature(self, app_id: str, feature: str, *, enabled: bool) -> ApplicationChangeResult:
        settings = self.catalog.set_feature(
            self.settings_provider(),
            app_id=app_id,
            feature=feature,
            enabled=enabled,
        )
        self._save(settings)
        return ApplicationChangeResult(settings, self.catalog.selected_ids(settings))

    def set_version(self, app_id: str, version: str) -> ApplicationChangeResult:
        settings = self.catalog.set_version(
            self.settings_provider(),
            app_id=app_id,
            version=version,
        )
        self._save(settings)
        return ApplicationChangeResult(settings, self.catalog.selected_ids(settings))

    def _save(self, settings: HomelabSettings) -> None:
        self.save_settings(settings)
        self.reload_runtime()
