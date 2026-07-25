from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from packaging.version import InvalidVersion, Version
except ImportError:  # pragma: no cover
    InvalidVersion = ValueError
    Version = None  # type: ignore[assignment]

from .catalog import Catalog
from .config import atomic_write_json
from .errors import ConfigurationError, ValidationError
from .locks import file_lock

LOCK_SCHEMA_VERSION = 4


def normalize_version(value: str, *, strip_prefix: str = "", append_suffix: str = "") -> str:
    result = value.strip()
    if strip_prefix and result.startswith(strip_prefix):
        result = result[len(strip_prefix):]
    if append_suffix and not result.endswith(append_suffix):
        result += append_suffix
    return result


def compare_versions(left: str, right: str) -> int:
    if Version is not None:
        try:
            a, b = Version(left.lstrip("v")), Version(right.lstrip("v"))
            return (a > b) - (a < b)
        except InvalidVersion:
            pass
    return (left > right) - (left < right)


def default_lock() -> dict[str, Any]:
    return {"schema_version": LOCK_SCHEMA_VERSION, "generated_at": None, "installer_version": None, "apps": {}}


def migrate_lock(data: dict[str, Any]) -> dict[str, Any]:
    version = data.get("schema_version", 1)
    if not isinstance(version, int) or version > LOCK_SCHEMA_VERSION:
        raise ConfigurationError(f"versions.lock.json usa un esquema futuro: {version}")
    apps: dict[str, Any] = {}
    for app_id, item in data.get("apps", {}).items():
        images = []
        for image in item.get("images", []):
            if isinstance(image, str):
                images.append({"service": "", "reference": image, "resolved": image, "image_id": ""})
            else:
                images.append(
                    {
                        "service": str(image.get("service", "")),
                        "reference": str(image.get("reference", "")),
                        "resolved": str(image.get("resolved", image.get("reference", ""))),
                        "image_id": str(image.get("image_id", "")),
                    }
                )
        apps[app_id] = {
            "version": str(item.get("version", "")),
            "module_checksum": str(item.get("module_checksum", "")),
            "images": images,
        }
    return {
        "schema_version": LOCK_SCHEMA_VERSION,
        "generated_at": data.get("generated_at"),
        "installer_version": data.get("installer_version"),
        "apps": apps,
    }


def validate_lock(data: dict[str, Any]) -> None:
    if data.get("schema_version") != LOCK_SCHEMA_VERSION:
        raise ValidationError(f"versions.lock.json debe usar schema_version {LOCK_SCHEMA_VERSION}")
    if set(data) != {"schema_version", "generated_at", "installer_version", "apps"}:
        raise ValidationError("versions.lock.json contiene claves desconocidas")
    if not isinstance(data["apps"], dict):
        raise ValidationError("versions.lock.json.apps debe ser un objeto")
    for app_id, item in data["apps"].items():
        if not isinstance(item, dict) or set(item) != {"version", "module_checksum", "images"}:
            raise ValidationError(f"Lock inválido para {app_id}")
        if not isinstance(item["images"], list):
            raise ValidationError(f"Lock de imágenes inválido para {app_id}")
        for image in item["images"]:
            if not isinstance(image, dict) or set(image) != {"service", "reference", "resolved", "image_id"}:
                raise ValidationError(f"Imagen bloqueada inválida para {app_id}")


class VersionLockStore:
    def __init__(self, path: Path, installer_version: str) -> None:
        self.path = path
        self.installer_version = installer_version
        self.lock_path = path.with_suffix(path.suffix + ".lock")
        self.data: dict[str, Any] = default_lock()

    def load(self) -> dict[str, Any]:
        with file_lock(self.lock_path):
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                except Exception as exc:
                    raise ConfigurationError(f"No se puede leer {self.path}: {exc}") from exc
                if not isinstance(raw, dict):
                    raise ConfigurationError("versions.lock.json debe contener un objeto")
                migrated = migrate_lock(raw)
            else:
                migrated = default_lock()
            validate_lock(migrated)
            if not self.path.exists() or migrated != raw:
                backup = self.path.with_name(f"{self.path.name}.v31-backup")
                if self.path.exists() and not backup.exists():
                    backup.write_bytes(self.path.read_bytes())
                    os.chmod(backup, 0o600)
                atomic_write_json(self.path, migrated)
            self.data = migrated
            return json.loads(json.dumps(migrated))

    def selected(self, app_id: str, catalog: Catalog, config: dict[str, Any]) -> str:
        configured = config.get("apps", {}).get(app_id, {}).get("version")
        if configured:
            return str(configured)
        locked = self.data.get("apps", {}).get(app_id, {}).get("version")
        if locked:
            return str(locked)
        return catalog.get(app_id).versions.recommended

    def save(self, data: dict[str, Any]) -> None:
        snapshot = migrate_lock(json.loads(json.dumps(data)))
        validate_lock(snapshot)
        with file_lock(self.lock_path):
            atomic_write_json(self.path, snapshot)
        self.data = snapshot

    def update_app(self, app_id: str, version: str, checksum: str, images: list[dict[str, str]]) -> None:
        with file_lock(self.lock_path):
            data = migrate_lock(json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else default_lock())
            data["apps"][app_id] = {"version": version, "module_checksum": checksum, "images": images}
            data["generated_at"] = datetime.now().astimezone().isoformat()
            data["installer_version"] = self.installer_version
            validate_lock(data)
            atomic_write_json(self.path, data)
            self.data = data


def image_references(module, version: str) -> list[str]:
    return [image.reference.replace("{version}", version) if image.versioned else image.reference for image in module.versions.images]
