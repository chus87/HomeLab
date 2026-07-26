from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, cast

from ..config_validation import validate_config
from ..types import JsonObject, JsonValue

AccessMode = Literal["public", "lan", "none"]
StorageMode = Literal["auto", "local", "hybrid"]
StorageBackend = Literal["unknown", "local", "nas"]
BackupBackend = Literal["filesystem", "restic"]
Weekday = Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _mapping(value: object, *, field_name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} debe ser un objeto")
    if not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field_name} contiene una clave no textual")
    return cast(Mapping[str, object], value)


def _text(value: object, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} debe ser texto")
    return value


def _boolean(value: object, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} debe ser booleano")
    return value


def _integer(value: object, *, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{field_name} debe ser un entero")
    return value


def _string_mapping(value: object, *, field_name: str) -> Mapping[str, str]:
    mapping = _mapping(value, field_name=field_name)
    if not all(isinstance(item, str) for item in mapping.values()):
        raise ValueError(f"{field_name} debe contener únicamente texto")
    return MappingProxyType(cast(dict[str, str], dict(mapping)))


def _enum(value: object, allowed: set[str], *, field_name: str) -> str:
    text = _text(value, field_name=field_name)
    if text not in allowed:
        options = ", ".join(sorted(allowed))
        raise ValueError(f"{field_name} debe ser uno de: {options}")
    return text


@dataclass(frozen=True, slots=True)
class AdminSettings:
    user: str
    email: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "AdminSettings":
        return cls(
            user=_text(value.get("user", "admin"), field_name="admin.user"),
            email=_text(value.get("email", ""), field_name="admin.email"),
        )

    def to_mapping(self) -> JsonObject:
        return {"user": self.user, "email": self.email}


@dataclass(frozen=True, slots=True)
class StorageSettings:
    mode: StorageMode
    active_backend: StorageBackend
    pinned: bool
    nas_mount: str
    nas_root: str
    backup_root: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "StorageSettings":
        mode = _enum(value.get("mode", "auto"), {"auto", "local", "hybrid"}, field_name="storage.mode")
        backend = _enum(
            value.get("active_backend", "unknown"),
            {"unknown", "local", "nas"},
            field_name="storage.active_backend",
        )
        return cls(
            mode=cast(StorageMode, mode),
            active_backend=cast(StorageBackend, backend),
            pinned=_boolean(value.get("pinned", False), field_name="storage.pinned"),
            nas_mount=_text(value.get("nas_mount", ""), field_name="storage.nas_mount"),
            nas_root=_text(value.get("nas_root", ""), field_name="storage.nas_root"),
            backup_root=_text(value.get("backup_root", ""), field_name="storage.backup_root"),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "mode": self.mode,
            "active_backend": self.active_backend,
            "pinned": self.pinned,
            "nas_mount": self.nas_mount,
            "nas_root": self.nas_root,
            "backup_root": self.backup_root,
        }


@dataclass(frozen=True, slots=True)
class BackupSettings:
    backend: BackupBackend
    restic_repository: str
    restic_password_file: str
    verify_after_backup: bool

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "BackupSettings":
        backend = _enum(
            value.get("backend", "filesystem"),
            {"filesystem", "restic"},
            field_name="backup.backend",
        )
        return cls(
            backend=cast(BackupBackend, backend),
            restic_repository=_text(
                value.get("restic_repository", ""), field_name="backup.restic_repository"
            ),
            restic_password_file=_text(
                value.get("restic_password_file", ""), field_name="backup.restic_password_file"
            ),
            verify_after_backup=_boolean(
                value.get("verify_after_backup", True), field_name="backup.verify_after_backup"
            ),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "backend": self.backend,
            "restic_repository": self.restic_repository,
            "restic_password_file": self.restic_password_file,
            "verify_after_backup": self.verify_after_backup,
        }


@dataclass(frozen=True, slots=True)
class NetworkSettings:
    server_ip: str
    proxy_name: str
    proxy_subnet: str
    lan_subnet: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "NetworkSettings":
        return cls(
            server_ip=_text(value.get("server_ip", ""), field_name="network.server_ip"),
            proxy_name=_text(value.get("proxy_name", "proxy"), field_name="network.proxy_name"),
            proxy_subnet=_text(
                value.get("proxy_subnet", "172.30.0.0/24"), field_name="network.proxy_subnet"
            ),
            lan_subnet=_text(value.get("lan_subnet", ""), field_name="network.lan_subnet"),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "server_ip": self.server_ip,
            "proxy_name": self.proxy_name,
            "proxy_subnet": self.proxy_subnet,
            "lan_subnet": self.lan_subnet,
        }


@dataclass(frozen=True, slots=True)
class DuckDnsSettings:
    base_domain: str
    enabled: bool

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "DuckDnsSettings":
        return cls(
            base_domain=_text(value.get("base_domain", ""), field_name="duckdns.base_domain"),
            enabled=_boolean(value.get("enabled", False), field_name="duckdns.enabled"),
        )

    def to_mapping(self) -> JsonObject:
        return {"base_domain": self.base_domain, "enabled": self.enabled}


@dataclass(frozen=True, slots=True)
class ScheduleSettings:
    backup_days: tuple[Weekday, ...]
    backup_time: str
    system_update_day: Weekday
    system_update_time: str
    retention: int

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "ScheduleSettings":
        valid_days = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
        raw_days = value.get("backup_days", ["Tue", "Fri"])
        if not isinstance(raw_days, list) or not all(isinstance(day, str) for day in raw_days):
            raise ValueError("schedules.backup_days debe ser una lista de texto")
        unknown_days = sorted(set(raw_days) - valid_days)
        if unknown_days:
            raise ValueError(f"schedules.backup_days contiene valores inválidos: {unknown_days}")
        normalized = tuple(cast(Weekday, day) for day in raw_days)
        system_day = _enum(
            value.get("system_update_day", "Sun"), valid_days, field_name="schedules.system_update_day"
        )
        retention = value.get("retention", 3)
        return cls(
            backup_days=normalized or ("Tue", "Fri"),
            backup_time=_text(value.get("backup_time", "03:00"), field_name="schedules.backup_time"),
            system_update_day=cast(Weekday, system_day),
            system_update_time=_text(
                value.get("system_update_time", "04:00"), field_name="schedules.system_update_time"
            ),
            retention=_integer(retention, field_name="schedules.retention"),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "backup_days": list(self.backup_days),
            "backup_time": self.backup_time,
            "system_update_day": self.system_update_day,
            "system_update_time": self.system_update_time,
            "retention": self.retention,
        }


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    selected: bool
    version: str
    domain: str
    access: AccessMode
    uses_nas: bool
    storage_paths: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    features: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "ApplicationSettings":
        access = _enum(
            value.get("access", "none"), {"public", "lan", "none"}, field_name="apps.*.access"
        )
        raw_features = value.get("features", [])
        if not isinstance(raw_features, list) or not all(isinstance(item, str) for item in raw_features):
            raise ValueError("apps.*.features debe ser una lista de texto")
        features = raw_features
        return cls(
            selected=_boolean(value.get("selected", False), field_name="apps.*.selected"),
            version=_text(value.get("version", ""), field_name="apps.*.version"),
            domain=_text(value.get("domain", ""), field_name="apps.*.domain"),
            access=cast(AccessMode, access),
            uses_nas=_boolean(value.get("uses_nas", False), field_name="apps.*.uses_nas"),
            storage_paths=_string_mapping(
                value.get("storage_paths", {}), field_name="apps.*.storage_paths"
            ),
            features=tuple(sorted({str(item) for item in features})),
        )

    def deployment_mapping(self) -> JsonObject:
        return self.to_mapping()

    def to_mapping(self) -> JsonObject:
        return {
            "selected": self.selected,
            "version": self.version,
            "domain": self.domain,
            "access": self.access,
            "uses_nas": self.uses_nas,
            "storage_paths": dict(self.storage_paths),
            "features": list(self.features),
        }


@dataclass(frozen=True, slots=True)
class MigrationSettings:
    imported_from: int | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "MigrationSettings":
        raw = value.get("imported_from")
        return cls(imported_from=raw if isinstance(raw, int) and not isinstance(raw, bool) else None)

    def to_mapping(self) -> JsonObject:
        return {"imported_from": self.imported_from} if self.imported_from is not None else {}


@dataclass(frozen=True, slots=True)
class HomelabSettings:
    schema_version: int
    user: str
    timezone: str
    local_root: str
    admin: AdminSettings
    storage: StorageSettings
    backup: BackupSettings
    network: NetworkSettings
    duckdns: DuckDnsSettings
    schedules: ScheduleSettings
    applications: Mapping[str, ApplicationSettings]
    migration: MigrationSettings | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "HomelabSettings":
        raw_apps = _mapping(value.get("apps", {}), field_name="apps")
        applications = MappingProxyType(
            {
                app_id: ApplicationSettings.from_mapping(
                    _mapping(item, field_name=f"apps.{app_id}")
                )
                for app_id, item in raw_apps.items()
            }
        )
        raw_migration = value.get("migration")
        return cls(
            schema_version=_integer(value.get("schema_version", 0), field_name="schema_version"),
            user=_text(value.get("user", ""), field_name="user"),
            timezone=_text(value.get("timezone", "Europe/Madrid"), field_name="timezone"),
            local_root=_text(value.get("local_root", ""), field_name="local_root"),
            admin=AdminSettings.from_mapping(_mapping(value.get("admin", {}), field_name="admin")),
            storage=StorageSettings.from_mapping(_mapping(value.get("storage", {}), field_name="storage")),
            backup=BackupSettings.from_mapping(_mapping(value.get("backup", {}), field_name="backup")),
            network=NetworkSettings.from_mapping(_mapping(value.get("network", {}), field_name="network")),
            duckdns=DuckDnsSettings.from_mapping(_mapping(value.get("duckdns", {}), field_name="duckdns")),
            schedules=ScheduleSettings.from_mapping(
                _mapping(value.get("schedules", {}), field_name="schedules")
            ),
            applications=applications,
            migration=MigrationSettings.from_mapping(_mapping(raw_migration, field_name="migration")) if isinstance(raw_migration, Mapping) else None,
        )

    def application(self, app_id: str) -> ApplicationSettings:
        return self.applications.get(app_id, ApplicationSettings(False, "", "", "none", False))

    def selected_application_ids(self) -> tuple[str, ...]:
        return tuple(app_id for app_id, item in self.applications.items() if item.selected)

    def to_mapping(self) -> JsonObject:
        result: JsonObject = {
            "schema_version": self.schema_version,
            "user": self.user,
            "timezone": self.timezone,
            "local_root": self.local_root,
            "admin": self.admin.to_mapping(),
            "storage": self.storage.to_mapping(),
            "backup": self.backup.to_mapping(),
            "network": self.network.to_mapping(),
            "duckdns": self.duckdns.to_mapping(),
            "schedules": self.schedules.to_mapping(),
            "apps": {app_id: app.to_mapping() for app_id, app in self.applications.items()},
        }
        if self.migration is not None:
            migration = self.migration.to_mapping()
            if migration:
                result["migration"] = migration
        return result

    def with_application(self, app_id: str, application: ApplicationSettings) -> "HomelabSettings":
        applications = dict(self.applications)
        applications[app_id] = application
        return HomelabSettings(
            schema_version=self.schema_version,
            user=self.user,
            timezone=self.timezone,
            local_root=self.local_root,
            admin=self.admin,
            storage=self.storage,
            backup=self.backup,
            network=self.network,
            duckdns=self.duckdns,
            schedules=self.schedules,
            applications=MappingProxyType(applications),
            migration=self.migration,
        )


def settings_from_json(value: JsonObject) -> HomelabSettings:
    """Deserializa configuración actual después de validarla estrictamente."""
    validate_config(value)
    return HomelabSettings.from_mapping(cast(Mapping[str, object], value))


def settings_to_json(value: HomelabSettings) -> JsonObject:
    result = value.to_mapping()
    return cast(JsonObject, {key: cast(JsonValue, item) for key, item in result.items()})
