from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

from ..types import JsonObject

BackupBackend = Literal["filesystem", "restic"]
BackupConsistency = Literal["application", "filesystem", "crash-consistent"]
BackupStatus = Literal["running", "succeeded", "failed"]


def _decode_object(value: object) -> JsonObject:
    if isinstance(value, dict):
        return cast(JsonObject, value)
    if not value:
        return {}
    try:
        loaded: object = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return cast(JsonObject, loaded) if isinstance(loaded, dict) else {}


def _decode_list(value: object) -> list[object]:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        loaded: object = json.loads(str(value))
    except (TypeError, ValueError):
        return []
    return loaded if isinstance(loaded, list) else []


@dataclass(frozen=True, slots=True)
class LockedImage:
    service: str
    reference: str
    resolved: str
    image_id: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "LockedImage":
        return cls(
            service=str(value.get("service", "")),
            reference=str(value.get("reference", "")),
            resolved=str(value.get("resolved", "")),
            image_id=str(value.get("image_id", "")),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "service": self.service,
            "reference": self.reference,
            "resolved": self.resolved,
            "image_id": self.image_id,
        }


@dataclass(frozen=True, slots=True)
class InstalledApplication:
    app_id: str
    version: str
    enabled: bool
    uses_nas: bool
    module_schema: int | None
    module_checksum: str | None
    storage_paths: Mapping[str, str]
    image_lock: tuple[LockedImage, ...]
    installed_at: str | None
    updated_at: str | None
    last_backup: str | None = None
    last_backup_path: str | None = None
    last_backup_id: str | None = None
    last_restore: str | None = None
    last_restore_source: str | None = None
    last_restore_version: str | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "InstalledApplication":
        storage = _decode_object(value.get("storage_json", value.get("storage_paths", {})))
        images = _decode_list(value.get("image_lock_json", value.get("image_lock", [])))
        schema = value.get("module_schema")
        return cls(
            app_id=str(value.get("app_id", "")),
            version=str(value.get("version", "")),
            enabled=bool(value.get("enabled", False)),
            uses_nas=bool(value.get("uses_nas", False)),
            module_schema=schema if isinstance(schema, int) and not isinstance(schema, bool) else None,
            module_checksum=str(value["module_checksum"]) if value.get("module_checksum") else None,
            storage_paths={str(key): str(item) for key, item in storage.items()},
            image_lock=tuple(
                LockedImage.from_mapping(item)
                for item in images
                if isinstance(item, Mapping)
            ),
            installed_at=str(value["installed_at"]) if value.get("installed_at") else None,
            updated_at=str(value["updated_at"]) if value.get("updated_at") else None,
            last_backup=str(value["last_backup"]) if value.get("last_backup") else None,
            last_backup_path=str(value["last_backup_path"]) if value.get("last_backup_path") else None,
            last_backup_id=str(value["last_backup_id"]) if value.get("last_backup_id") else None,
            last_restore=str(value["last_restore"]) if value.get("last_restore") else None,
            last_restore_source=str(value["last_restore_source"]) if value.get("last_restore_source") else None,
            last_restore_version=str(value["last_restore_version"]) if value.get("last_restore_version") else None,
        )

    def to_mapping(self) -> JsonObject:
        return {
            "app_id": self.app_id,
            "version": self.version,
            "enabled": self.enabled,
            "uses_nas": self.uses_nas,
            "module_schema": self.module_schema,
            "module_checksum": self.module_checksum,
            "storage_paths": dict(self.storage_paths),
            "image_lock": [item.to_mapping() for item in self.image_lock],
            "installed_at": self.installed_at,
            "updated_at": self.updated_at,
            "last_backup": self.last_backup,
            "last_backup_path": self.last_backup_path,
            "last_backup_id": self.last_backup_id,
            "last_restore": self.last_restore,
            "last_restore_source": self.last_restore_source,
            "last_restore_version": self.last_restore_version,
        }


@dataclass(frozen=True, slots=True)
class BackupRecord:
    backup_id: str
    app_id: str
    backend: BackupBackend
    path: str
    version: str
    consistency: BackupConsistency
    status: BackupStatus
    created_at: str
    verified_at: str | None
    manifest: JsonObject

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "BackupRecord":
        return cls(
            backup_id=str(value.get("backup_id", "")),
            app_id=str(value.get("app_id", "")),
            backend=cast(BackupBackend, str(value.get("backend", ""))),
            path=str(value.get("path", "")),
            version=str(value.get("version", "")),
            consistency=cast(BackupConsistency, str(value.get("consistency", ""))),
            status=cast(BackupStatus, str(value.get("status", ""))),
            created_at=str(value.get("created_at", "")),
            verified_at=str(value["verified_at"]) if value.get("verified_at") else None,
            manifest=_decode_object(value.get("manifest_json", value.get("manifest", {}))),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "backup_id": self.backup_id,
            "app_id": self.app_id,
            "backend": self.backend,
            "path": self.path,
            "version": self.version,
            "consistency": self.consistency,
            "status": self.status,
            "created_at": self.created_at,
            "verified_at": self.verified_at,
            "manifest": self.manifest,
        }


@dataclass(frozen=True, slots=True)
class ResticRepositoryRecord:
    repository: str
    backend: str
    repository_id: str
    mountpoint: str
    filesystem: str
    created_at: str
    verified_at: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "ResticRepositoryRecord":
        return cls(*(str(value.get(name, "")) for name in (
            "repository", "backend", "repository_id", "mountpoint", "filesystem", "created_at", "verified_at"
        )))

    def to_mapping(self) -> JsonObject:
        return {
            "repository": self.repository,
            "backend": self.backend,
            "repository_id": self.repository_id,
            "mountpoint": self.mountpoint,
            "filesystem": self.filesystem,
            "created_at": self.created_at,
            "verified_at": self.verified_at,
        }


@dataclass(frozen=True, slots=True)
class NasState:
    available: bool
    checked_at: str | None
    last_change: str | None
    stopped_apps: tuple[str, ...]

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "NasState":
        raw = _decode_list(value.get("stopped_apps_json", value.get("stopped_apps", [])))
        return cls(
            available=bool(value.get("available", False)),
            checked_at=str(value["checked_at"]) if value.get("checked_at") else None,
            last_change=str(value["last_change"]) if value.get("last_change") else None,
            stopped_apps=tuple(str(item) for item in raw),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "available": self.available,
            "checked_at": self.checked_at,
            "last_change": self.last_change,
            "stopped_apps": list(self.stopped_apps),
        }


@dataclass(frozen=True, slots=True)
class ManagedDnsRecord:
    domain: str
    app_id: str
    address: str
    updated_at: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "ManagedDnsRecord":
        return cls(*(str(value.get(name, "")) for name in ("domain", "app_id", "address", "updated_at")))

    def to_mapping(self) -> JsonObject:
        return {"domain": self.domain, "app_id": self.app_id, "address": self.address, "updated_at": self.updated_at}


@dataclass(frozen=True, slots=True)
class ManagedProxyHost:
    app_id: str
    domain: str
    remote_id: int | None
    certificate_id: int | None
    updated_at: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "ManagedProxyHost":
        remote = value.get("remote_id")
        certificate = value.get("certificate_id")
        return cls(
            app_id=str(value.get("app_id", "")),
            domain=str(value.get("domain", "")),
            remote_id=remote if isinstance(remote, int) and not isinstance(remote, bool) else None,
            certificate_id=certificate if isinstance(certificate, int) and not isinstance(certificate, bool) else None,
            updated_at=str(value.get("updated_at", "")),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "app_id": self.app_id,
            "domain": self.domain,
            "remote_id": self.remote_id,
            "certificate_id": self.certificate_id,
            "updated_at": self.updated_at,
        }
