from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, cast

from ..types import JsonObject, JsonValue

AccessMode = Literal["public", "lan", "none"]
StorageMode = Literal["auto", "local", "hybrid"]
StorageBackend = Literal["unknown", "local", "nas"]
BackupBackend = Literal["filesystem", "restic"]
Weekday = Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _string_mapping(value: object) -> Mapping[str, str]:
    return MappingProxyType({str(key): str(item) for key, item in _mapping(value).items()})


def _enum(value: object, allowed: set[str], default: str) -> str:
    text = str(value)
    return text if text in allowed else default


@dataclass(frozen=True, slots=True)
class AdminSettings:
    user: str
    email: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "AdminSettings":
        return cls(user=str(value.get("user", "admin")), email=str(value.get("email", "")))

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
        mode = _enum(value.get("mode", "auto"), {"auto", "local", "hybrid"}, "auto")
        backend = _enum(value.get("active_backend", "unknown"), {"unknown", "local", "nas"}, "unknown")
        return cls(
            mode=cast(StorageMode, mode),
            active_backend=cast(StorageBackend, backend),
            pinned=bool(value.get("pinned", False)),
            nas_mount=str(value.get("nas_mount", "")),
            nas_root=str(value.get("nas_root", "")),
            backup_root=str(value.get("backup_root", "")),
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
        backend = _enum(value.get("backend", "filesystem"), {"filesystem", "restic"}, "filesystem")
        return cls(
            backend=cast(BackupBackend, backend),
            restic_repository=str(value.get("restic_repository", "")),
            restic_password_file=str(value.get("restic_password_file", "")),
            verify_after_backup=bool(value.get("verify_after_backup", True)),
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
            server_ip=str(value.get("server_ip", "")),
            proxy_name=str(value.get("proxy_name", "proxy")),
            proxy_subnet=str(value.get("proxy_subnet", "172.30.0.0/24")),
            lan_subnet=str(value.get("lan_subnet", "")),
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
        return cls(base_domain=str(value.get("base_domain", "")), enabled=bool(value.get("enabled", False)))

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
        days = raw_days if isinstance(raw_days, list) else ["Tue", "Fri"]
        normalized = tuple(cast(Weekday, str(day)) for day in days if str(day) in valid_days)
        system_day = _enum(value.get("system_update_day", "Sun"), valid_days, "Sun")
        retention = value.get("retention", 3)
        return cls(
            backup_days=normalized or ("Tue", "Fri"),
            backup_time=str(value.get("backup_time", "03:00")),
            system_update_day=cast(Weekday, system_day),
            system_update_time=str(value.get("system_update_time", "04:00")),
            retention=int(retention) if isinstance(retention, int) and not isinstance(retention, bool) else 3,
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
        access = _enum(value.get("access", "none"), {"public", "lan", "none"}, "none")
        raw_features = value.get("features", [])
        features = raw_features if isinstance(raw_features, list) else []
        return cls(
            selected=bool(value.get("selected", False)),
            version=str(value.get("version", "")),
            domain=str(value.get("domain", "")),
            access=cast(AccessMode, access),
            uses_nas=bool(value.get("uses_nas", False)),
            storage_paths=_string_mapping(value.get("storage_paths", {})),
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
        raw_apps = _mapping(value.get("apps", {}))
        applications = MappingProxyType(
            {
                str(app_id): ApplicationSettings.from_mapping(_mapping(item))
                for app_id, item in raw_apps.items()
                if isinstance(item, Mapping)
            }
        )
        raw_migration = value.get("migration")
        return cls(
            schema_version=int(value.get("schema_version", 0)),
            user=str(value.get("user", "")),
            timezone=str(value.get("timezone", "Europe/Madrid")),
            local_root=str(value.get("local_root", "")),
            admin=AdminSettings.from_mapping(_mapping(value.get("admin", {}))),
            storage=StorageSettings.from_mapping(_mapping(value.get("storage", {}))),
            backup=BackupSettings.from_mapping(_mapping(value.get("backup", {}))),
            network=NetworkSettings.from_mapping(_mapping(value.get("network", {}))),
            duckdns=DuckDnsSettings.from_mapping(_mapping(value.get("duckdns", {}))),
            schedules=ScheduleSettings.from_mapping(_mapping(value.get("schedules", {}))),
            applications=applications,
            migration=MigrationSettings.from_mapping(_mapping(raw_migration)) if isinstance(raw_migration, Mapping) else None,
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
    return HomelabSettings.from_mapping(cast(Mapping[str, object], value))


def settings_to_json(value: HomelabSettings) -> JsonObject:
    result = value.to_mapping()
    return cast(JsonObject, {key: cast(JsonValue, item) for key, item in result.items()})
