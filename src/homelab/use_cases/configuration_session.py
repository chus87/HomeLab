from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ..models.configuration import AccessMode, HomelabSettings
from ..types import JsonValue
from .configuration import ConfigurationUseCase, NetworkDetection


@dataclass(frozen=True, slots=True)
class ConfigurationChangeResult:
    settings: HomelabSettings
    changed: bool


class ConfigurationSessionUseCase:
    def __init__(
        self,
        configuration: ConfigurationUseCase,
        settings_provider: Callable[[], HomelabSettings],
        save_settings: Callable[[HomelabSettings], None],
        reload_runtime: Callable[[], None],
        validate_current: Callable[[], None],
    ) -> None:
        self.configuration = configuration
        self.settings_provider = settings_provider
        self.save_settings = save_settings
        self.reload_runtime = reload_runtime
        self.validate_current = validate_current

    def current(self) -> HomelabSettings:
        return self.settings_provider()

    def validate(self) -> bool:
        self.validate_current()
        return True


    def _persist(
        self,
        current: HomelabSettings,
        updated: HomelabSettings,
        *,
        dry_run: bool,
    ) -> ConfigurationChangeResult:
        if not dry_run:
            self.save_settings(updated)
            self.reload_runtime()
        return ConfigurationChangeResult(updated, updated != current)

    def set_storage(self, storage: Mapping[str, object], *, dry_run: bool = False) -> ConfigurationChangeResult:
        current = self.settings_provider()
        return self._persist(current, self.configuration.set_storage(current, storage), dry_run=dry_run)

    def set_backup(
        self,
        *,
        backend: str,
        repository: str,
        password_file: str,
        dry_run: bool = False,
    ) -> ConfigurationChangeResult:
        current = self.settings_provider()
        updated = self.configuration.set_backup(
            current,
            backend=backend,
            repository=repository,
            password_file=password_file,
        )
        return self._persist(current, updated, dry_run=dry_run)

    def set_admin(self, *, user: str, email: str, dry_run: bool = False) -> ConfigurationChangeResult:
        current = self.settings_provider()
        return self._persist(
            current,
            self.configuration.set_admin(current, user=user, email=email),
            dry_run=dry_run,
        )

    def set_network(self, detection: NetworkDetection, *, dry_run: bool = False) -> ConfigurationChangeResult:
        current = self.settings_provider()
        return self._persist(
            current,
            self.configuration.set_network(current, detection),
            dry_run=dry_run,
        )

    def set_duckdns(self, *, base_domain: str, dry_run: bool = False) -> ConfigurationChangeResult:
        current = self.settings_provider()
        return self._persist(
            current,
            self.configuration.set_duckdns(current, base_domain=base_domain),
            dry_run=dry_run,
        )

    def set_application_domain(
        self,
        *,
        app_id: str,
        domain: str,
        access: AccessMode,
        dry_run: bool = False,
    ) -> ConfigurationChangeResult:
        current = self.settings_provider()
        return self._persist(
            current,
            self.configuration.set_application_domain(
                current,
                app_id=app_id,
                domain=domain,
                access=access,
            ),
            dry_run=dry_run,
        )

    def set_path(
        self,
        path: tuple[str, ...],
        value: JsonValue,
        *,
        dry_run: bool = False,
    ) -> ConfigurationChangeResult:
        current = self.settings_provider()
        updated = self.configuration.set_json_path(current, path=path, value=value)
        return self._persist(current, updated, dry_run=dry_run)
