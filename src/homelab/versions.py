from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import cast

from packaging.version import InvalidVersion, Version

from .catalog import Catalog
from .config import atomic_write_json
from .errors import ConfigurationError, ValidationError
from .locks import file_lock
from .models import ApplicationModule
from .types import JsonObject

LOCK_SCHEMA_VERSION = 4


def normalize_version(value: str, *, strip_prefix: str = "", append_suffix: str = "") -> str:
    result = value.strip()
    if strip_prefix and result.startswith(strip_prefix):
        result = result[len(strip_prefix) :]
    if append_suffix and not result.endswith(append_suffix):
        result += append_suffix
    return result


def compare_versions(left: str, right: str) -> int:
    try:
        a, b = Version(left.lstrip("v")), Version(right.lstrip("v"))
        return (a > b) - (a < b)
    except InvalidVersion:
        return (left > right) - (left < right)


def default_lock() -> JsonObject:
    return {
        "schema_version": LOCK_SCHEMA_VERSION,
        "generated_at": None,
        "installer_version": None,
        "apps": {},
    }


def _object(value: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ConfigurationError(f"{label} debe ser un objeto")
    return cast(Mapping[str, object], value)


def _images(value: object, *, app_id: str) -> list[JsonObject]:
    if not isinstance(value, list):
        raise ConfigurationError(f"Lock de imágenes inválido para {app_id}")
    images: list[JsonObject] = []
    for raw_image in value:
        if isinstance(raw_image, str):
            images.append({"service": "", "reference": raw_image, "resolved": raw_image, "image_id": ""})
            continue
        image = _object(raw_image, label=f"Imagen bloqueada de {app_id}")
        images.append(
            {
                "service": str(image.get("service", "")),
                "reference": str(image.get("reference", "")),
                "resolved": str(image.get("resolved", image.get("reference", ""))),
                "image_id": str(image.get("image_id", "")),
            }
        )
    return images


def migrate_lock(data: JsonObject) -> JsonObject:
    version = data.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version > LOCK_SCHEMA_VERSION:
        raise ConfigurationError(f"versions.lock.json usa un esquema futuro: {version}")
    raw_apps = _object(data.get("apps", {}), label="versions.lock.json.apps")
    apps: JsonObject = {}
    for app_id, raw_item in raw_apps.items():
        item = _object(raw_item, label=f"Lock de {app_id}")
        apps[app_id] = {
            "version": str(item.get("version", "")),
            "module_checksum": str(item.get("module_checksum", "")),
            "images": _images(item.get("images", []), app_id=app_id),
        }
    return {
        "schema_version": LOCK_SCHEMA_VERSION,
        "generated_at": data.get("generated_at"),
        "installer_version": data.get("installer_version"),
        "apps": apps,
    }


def validate_lock(data: JsonObject) -> None:
    if data.get("schema_version") != LOCK_SCHEMA_VERSION:
        raise ValidationError(f"versions.lock.json debe usar schema_version {LOCK_SCHEMA_VERSION}")
    if set(data) != {"schema_version", "generated_at", "installer_version", "apps"}:
        raise ValidationError("versions.lock.json contiene claves desconocidas")
    apps = data.get("apps")
    if not isinstance(apps, dict):
        raise ValidationError("versions.lock.json.apps debe ser un objeto")
    for app_id, raw_item in apps.items():
        if not isinstance(raw_item, dict) or set(raw_item) != {"version", "module_checksum", "images"}:
            raise ValidationError(f"Lock inválido para {app_id}")
        images = raw_item.get("images")
        if not isinstance(images, list):
            raise ValidationError(f"Lock de imágenes inválido para {app_id}")
        for image in images:
            if not isinstance(image, dict) or set(image) != {"service", "reference", "resolved", "image_id"}:
                raise ValidationError(f"Imagen bloqueada inválida para {app_id}")


class VersionLockStore:
    def __init__(self, path: Path, installer_version: str) -> None:
        self.path = path
        self.installer_version = installer_version
        self.lock_path = path.with_suffix(path.suffix + ".lock")
        self.data: JsonObject = default_lock()

    def _read(self) -> JsonObject:
        try:
            loaded: object = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"No se puede leer {self.path}: {exc}") from exc
        if not isinstance(loaded, dict) or not all(isinstance(key, str) for key in loaded):
            raise ConfigurationError("versions.lock.json debe contener un objeto")
        return cast(JsonObject, loaded)

    def load(self) -> JsonObject:
        with file_lock(self.lock_path):
            original = self._read() if self.path.exists() else None
            migrated = migrate_lock(original if original is not None else default_lock())
            validate_lock(migrated)
            if original is None or migrated != original:
                backup = self.path.with_name(f"{self.path.name}.v31-backup")
                if original is not None and not backup.exists():
                    backup.write_bytes(self.path.read_bytes())
                    os.chmod(backup, 0o600)
                atomic_write_json(self.path, migrated)
            self.data = migrated
            return cast(JsonObject, json.loads(json.dumps(migrated)))

    def selected(self, app_id: str, catalog: Catalog, config: JsonObject) -> str:
        raw_apps = config.get("apps", {})
        configured = raw_apps.get(app_id, {}).get("version") if isinstance(raw_apps, dict) else None
        if configured:
            return str(configured)
        locked_apps = self.data.get("apps", {})
        locked = locked_apps.get(app_id, {}).get("version") if isinstance(locked_apps, dict) else None
        if locked:
            return str(locked)
        return catalog.get(app_id).versions.recommended

    def save(self, data: JsonObject) -> None:
        snapshot = migrate_lock(cast(JsonObject, json.loads(json.dumps(data))))
        validate_lock(snapshot)
        with file_lock(self.lock_path):
            atomic_write_json(self.path, snapshot)
        self.data = snapshot

    def update_app(self, app_id: str, version: str, checksum: str, images: list[dict[str, str]]) -> None:
        with file_lock(self.lock_path):
            data = migrate_lock(self._read() if self.path.exists() else default_lock())
            apps = data["apps"]
            assert isinstance(apps, dict)
            apps[app_id] = {"version": version, "module_checksum": checksum, "images": images}
            data["generated_at"] = datetime.now().astimezone().isoformat()
            data["installer_version"] = self.installer_version
            validate_lock(data)
            atomic_write_json(self.path, data)
            self.data = data


def image_references(module: ApplicationModule, version: str) -> list[str]:
    return [
        image.reference.replace("{version}", version) if image.versioned else image.reference
        for image in module.versions.images
    ]
