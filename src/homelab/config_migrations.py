from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Callable, cast

from .errors import ConfigurationError
from .types import JsonObject, JsonValue

CURRENT_CONFIG_SCHEMA = 4
DefaultsFactory = Callable[[str, Path], JsonObject]


def _merge_defaults(value: JsonValue, defaults: JsonValue) -> JsonValue:
    if isinstance(defaults, dict):
        current = value if isinstance(value, dict) else {}
        merged: JsonObject = {
            key: _merge_defaults(current.get(key), default)
            for key, default in defaults.items()
        }
        for key, item in current.items():
            if key not in defaults:
                merged[key] = deepcopy(item)
        return merged
    return deepcopy(defaults if value is None else value)


def _migrate_to(data: JsonObject, target: int, defaults: JsonObject) -> JsonObject:
    version = data.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool):
        raise ConfigurationError(f"La configuración usa un esquema futuro o inválido: {version}")
    if version >= target:
        return deepcopy(data)
    migrated = cast(JsonObject, _merge_defaults(data, defaults))
    migrated["schema_version"] = target
    return migrated


def migrate_v1_to_v2(data: JsonObject, defaults: JsonObject) -> JsonObject:
    """Normaliza las secciones históricas de administración, red y almacenamiento."""
    return _migrate_to(data, 2, defaults)


def migrate_v2_to_v3(data: JsonObject, defaults: JsonObject) -> JsonObject:
    """Añade opciones de backup, horarios y metadatos de aplicaciones."""
    return _migrate_to(data, 3, defaults)


def migrate_v3_to_v4(data: JsonObject, defaults: JsonObject) -> JsonObject:
    """Completa funciones opcionales, rutas persistentes y estado del backend."""
    return _migrate_to(data, 4, defaults)


def _normalize_applications(data: JsonObject) -> None:
    raw_apps = data.get("apps")
    if not isinstance(raw_apps, dict):
        data["apps"] = {}
        return
    defaults: JsonObject = {
        "selected": False,
        "version": "",
        "domain": "",
        "access": "none",
        "uses_nas": False,
        "storage_paths": {},
        "features": [],
    }
    normalized: JsonObject = {}
    for app_id, raw_app in raw_apps.items():
        app = raw_app if isinstance(raw_app, dict) else {}
        normalized[str(app_id)] = cast(JsonObject, _merge_defaults(app, defaults))
    data["apps"] = normalized


MIGRATIONS = (
    migrate_v1_to_v2,
    migrate_v2_to_v3,
    migrate_v3_to_v4,
)


def migrate_config(
    data: JsonObject,
    user: str,
    home: Path,
    defaults_factory: DefaultsFactory,
) -> JsonObject:
    version = data.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1 or version > CURRENT_CONFIG_SCHEMA:
        raise ConfigurationError(f"La configuración usa un esquema futuro o inválido: {version}")
    defaults = defaults_factory(user, home)
    migrated = deepcopy(data)
    for migration in MIGRATIONS:
        migrated = migration(migrated, defaults)
    migrated = cast(JsonObject, _merge_defaults(migrated, defaults))
    migrated["schema_version"] = CURRENT_CONFIG_SCHEMA
    migrated["user"] = str(migrated.get("user") or user)
    if version < CURRENT_CONFIG_SCHEMA:
        _normalize_applications(migrated)
        raw_migration = migrated.get("migration")
        metadata = raw_migration if isinstance(raw_migration, dict) else {}
        metadata["imported_from"] = version
        migrated["migration"] = metadata
    return migrated
