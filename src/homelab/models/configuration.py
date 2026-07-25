from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, cast

AccessMode = Literal["public", "lan", "none"]
StorageMode = Literal["auto", "local", "hybrid"]
StorageBackend = Literal["unknown", "local", "nas"]
BackupBackend = Literal["filesystem", "restic"]


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    selected: bool
    version: str
    domain: str
    access: AccessMode
    uses_nas: bool
    storage_paths: Mapping[str, str] = field(default_factory=dict)
    features: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ApplicationSettings":
        access = str(value.get("access", "none"))
        if access not in {"public", "lan", "none"}:
            access = "none"
        return cls(
            selected=bool(value.get("selected", False)),
            version=str(value.get("version", "")),
            domain=str(value.get("domain", "")),
            access=cast(AccessMode, access),
            uses_nas=bool(value.get("uses_nas", False)),
            storage_paths={str(key): str(path) for key, path in dict(value.get("storage_paths", {})).items()},
            features=tuple(sorted({str(item) for item in value.get("features", [])})),
        )

    def deployment_mapping(self) -> dict[str, Any]:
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
class StorageSettings:
    mode: StorageMode
    active_backend: StorageBackend
    pinned: bool
    nas_mount: str
    nas_root: str
    backup_root: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "StorageSettings":
        mode = str(value.get("mode", "auto"))
        backend = str(value.get("active_backend", "unknown"))
        return cls(
            mode=cast(StorageMode, mode if mode in {"auto", "local", "hybrid"} else "auto"),
            active_backend=cast(
                StorageBackend, backend if backend in {"unknown", "local", "nas"} else "unknown"
            ),
            pinned=bool(value.get("pinned", False)),
            nas_mount=str(value.get("nas_mount", "")),
            nas_root=str(value.get("nas_root", "")),
            backup_root=str(value.get("backup_root", "")),
        )


@dataclass(frozen=True, slots=True)
class NetworkSettings:
    server_ip: str
    proxy_name: str
    proxy_subnet: str
    lan_subnet: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "NetworkSettings":
        return cls(
            server_ip=str(value.get("server_ip", "")),
            proxy_name=str(value.get("proxy_name", "proxy")),
            proxy_subnet=str(value.get("proxy_subnet", "172.30.0.0/24")),
            lan_subnet=str(value.get("lan_subnet", "")),
        )


@dataclass(frozen=True, slots=True)
class HomelabSettings:
    schema_version: int
    user: str
    timezone: str
    local_root: str
    storage: StorageSettings
    network: NetworkSettings
    applications: Mapping[str, ApplicationSettings]

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "HomelabSettings":
        apps = value.get("apps", {})
        return cls(
            schema_version=int(value.get("schema_version", 0)),
            user=str(value.get("user", "")),
            timezone=str(value.get("timezone", "Europe/Madrid")),
            local_root=str(value.get("local_root", "")),
            storage=StorageSettings.from_mapping(dict(value.get("storage", {}))),
            network=NetworkSettings.from_mapping(dict(value.get("network", {}))),
            applications={
                str(app_id): ApplicationSettings.from_mapping(dict(item))
                for app_id, item in dict(apps).items()
                if isinstance(item, Mapping)
            },
        )

    def application(self, app_id: str) -> ApplicationSettings:
        return self.applications.get(app_id, ApplicationSettings(False, "", "", "none", False))

    def selected_application_ids(self) -> tuple[str, ...]:
        return tuple(app_id for app_id, item in self.applications.items() if item.selected)
