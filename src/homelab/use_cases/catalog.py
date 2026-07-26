from __future__ import annotations

from dataclasses import dataclass, replace

from ..catalog import Catalog
from ..errors import ValidationError
from ..models.configuration import HomelabSettings


@dataclass(frozen=True, slots=True)
class ApplicationSelectionResult:
    settings: HomelabSettings
    selected_ids: tuple[str, ...]


class CatalogUseCase:
    """Reglas de selección, funciones opcionales y versiones del catálogo."""

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog

    def selected_ids(self, settings: HomelabSettings) -> tuple[str, ...]:
        requested = (
            app_id
            for app_id, item in settings.applications.items()
            if item.selected and app_id in self.catalog.active()
        )
        return tuple(self.catalog.topological_order(requested))

    def set_feature(
        self,
        settings: HomelabSettings,
        *,
        app_id: str,
        feature: str,
        enabled: bool,
    ) -> HomelabSettings:
        module = self.catalog.get(app_id)
        supported = set(module.security.optional_features)
        if feature not in supported:
            raise ValidationError(f"{app_id}: función no soportada: {feature}")
        current = settings.application(app_id)
        features = set(current.features)
        if enabled:
            features.add(feature)
        else:
            features.discard(feature)
        return settings.with_application(
            app_id,
            replace(current, features=tuple(sorted(features))),
        )

    def set_selected(
        self,
        settings: HomelabSettings,
        *,
        app_ids: tuple[str, ...],
        selected: bool,
    ) -> ApplicationSelectionResult:
        for app_id in app_ids:
            self.catalog.get(app_id)
        updated = settings
        for app_id in app_ids:
            current = updated.application(app_id)
            updated = updated.with_application(app_id, replace(current, selected=selected))
        if selected:
            updated = self._apply_dependency_closure(updated)
        return ApplicationSelectionResult(updated, self.selected_ids(updated))

    def select_indexes(
        self,
        settings: HomelabSettings,
        *,
        indexes: set[int],
    ) -> ApplicationSelectionResult:
        active = sorted(
            self.catalog.active().values(),
            key=lambda item: (item.order, item.name.lower()),
        )
        updated = settings
        for index, module in enumerate(active, 1):
            current = updated.application(module.id)
            updated = updated.with_application(
                module.id,
                replace(current, selected=index in indexes),
            )
        updated = self._apply_dependency_closure(updated)
        return ApplicationSelectionResult(updated, self.selected_ids(updated))

    def set_version(self, settings: HomelabSettings, *, app_id: str, version: str) -> HomelabSettings:
        if not version.strip():
            raise ValidationError(f"{app_id}: la versión no puede quedar vacía")
        self.catalog.get(app_id)
        current = settings.application(app_id)
        return settings.with_application(app_id, replace(current, version=version.strip()))

    def _apply_dependency_closure(self, settings: HomelabSettings) -> HomelabSettings:
        requested = (app_id for app_id, item in settings.applications.items() if item.selected)
        closure = self.catalog.closure(requested)
        updated = settings
        for app_id in closure:
            current = updated.application(app_id)
            if not current.selected:
                updated = updated.with_application(app_id, replace(current, selected=True))
        return updated
