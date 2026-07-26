from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass, replace

from ..catalog import Catalog
from ..errors import ValidationError
from ..models.configuration import (
    AccessMode,
    AdminSettings,
    ApplicationSettings,
    BackupSettings,
    DuckDnsSettings,
    HomelabSettings,
    NetworkSettings,
    StorageSettings,
    settings_from_json,
    settings_to_json,
)
from ..types import JsonValue


@dataclass(frozen=True, slots=True)
class NetworkDetection:
    server_ip: str = ""
    interface: str = ""
    lan_subnet: str = ""


class ConfigurationUseCase:
    """Transformaciones tipadas de configuración sin consola ni ``argparse``."""

    def __init__(self, catalog: Catalog | None = None) -> None:
        self.catalog = catalog

    def set_storage(
        self,
        settings: HomelabSettings,
        storage: Mapping[str, object],
    ) -> HomelabSettings:
        return replace(settings, storage=StorageSettings.from_mapping(storage))

    def set_backup(
        self,
        settings: HomelabSettings,
        *,
        backend: str,
        repository: str,
        password_file: str,
    ) -> HomelabSettings:
        if backend not in {"filesystem", "restic"}:
            raise ValidationError("Backend de backup no válido")
        return replace(
            settings,
            backup=BackupSettings.from_mapping(
                {
                    "backend": backend,
                    "restic_repository": repository,
                    "restic_password_file": password_file,
                    "verify_after_backup": settings.backup.verify_after_backup,
                }
            ),
        )

    def set_admin(self, settings: HomelabSettings, *, user: str, email: str) -> HomelabSettings:
        return replace(settings, admin=AdminSettings(user=user, email=email))

    def set_network(
        self,
        settings: HomelabSettings,
        detection: NetworkDetection,
    ) -> HomelabSettings:
        if not detection.server_ip:
            return settings
        network = NetworkSettings(
            server_ip=detection.server_ip,
            proxy_name=settings.network.proxy_name,
            proxy_subnet=settings.network.proxy_subnet,
            lan_subnet=detection.lan_subnet or settings.network.lan_subnet,
        )
        return replace(settings, network=network)

    def set_duckdns(self, settings: HomelabSettings, *, base_domain: str) -> HomelabSettings:
        return replace(
            settings,
            duckdns=DuckDnsSettings(base_domain=base_domain, enabled=bool(base_domain)),
        )

    def set_application_domain(
        self,
        settings: HomelabSettings,
        *,
        app_id: str,
        domain: str,
        access: AccessMode,
    ) -> HomelabSettings:
        if self.catalog is not None:
            self.catalog.get(app_id)
        current = settings.application(app_id)
        application = ApplicationSettings(
            selected=current.selected,
            version=current.version,
            domain=domain,
            access=access,
            uses_nas=current.uses_nas,
            storage_paths=current.storage_paths,
            features=current.features,
        )
        return settings.with_application(app_id, application)

    def set_json_path(
        self,
        settings: HomelabSettings,
        *,
        path: tuple[str, ...],
        value: JsonValue,
    ) -> HomelabSettings:
        if not path:
            raise ValidationError("La clave de configuración no puede quedar vacía")
        data = settings_to_json(settings)
        target: dict[str, JsonValue] = data
        for part in path[:-1]:
            current = target.get(part)
            if current is None:
                child: dict[str, JsonValue] = {}
                target[part] = child
                target = child
            elif isinstance(current, dict):
                target = current
            else:
                raise ValidationError(
                    f"No se puede crear {'.'.join(path)}: {part} no es un objeto"
                )
        target[path[-1]] = value
        return settings_from_json(data)


def parse_network(route_output: str, addresses_output: str = "") -> NetworkDetection:
    server_ip = ""
    interface = ""
    parts = route_output.split()
    for index, part in enumerate(parts):
        if part == "src" and index + 1 < len(parts):
            server_ip = parts[index + 1]
        elif part == "dev" and index + 1 < len(parts):
            interface = parts[index + 1]
    lan_subnet = ""
    for token in addresses_output.split():
        if "/" not in token or not token[0].isdigit():
            continue
        try:
            lan_subnet = str(ipaddress.ip_interface(token).network)
        except ValueError:
            continue
        break
    return NetworkDetection(server_ip=server_ip, interface=interface, lan_subnet=lan_subnet)
