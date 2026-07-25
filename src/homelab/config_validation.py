from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TypeGuard

from .errors import ValidationError
from .types import JsonObject

CONFIG_SCHEMA_VERSION = 4
APP_ID_RE = re.compile(r"^[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?$")
TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
VALID_DAYS = frozenset({"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"})


def _is_object(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, Mapping) and all(isinstance(key, str) for key in value)


def _object(value: object, label: str) -> Mapping[str, object]:
    if not _is_object(value):
        raise ValidationError(f"{label}: tipo no válido")
    return value


def _string(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{label}: tipo no válido")
    return value


def _boolean(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{label}: tipo no válido")
    return value


def _exact_keys(value: Mapping[str, object], expected: set[str], label: str) -> None:
    if set(value) != expected:
        raise ValidationError(f"{label} no contiene exactamente las claves esperadas")


def validate_root(data: Mapping[str, object]) -> None:
    allowed = {
        "schema_version",
        "user",
        "timezone",
        "local_root",
        "admin",
        "storage",
        "backup",
        "network",
        "duckdns",
        "schedules",
        "apps",
        "migration",
    }
    unknown = set(data) - allowed
    if unknown:
        raise ValidationError(f"Claves desconocidas en config.json: {', '.join(sorted(unknown))}")
    if data.get("schema_version") != CONFIG_SCHEMA_VERSION:
        raise ValidationError(f"schema_version debe ser {CONFIG_SCHEMA_VERSION}")
    _string(data.get("user"), "user")
    _string(data.get("timezone"), "timezone")
    local_root = _string(data.get("local_root"), "local_root")
    if not local_root.startswith("/"):
        raise ValidationError("local_root debe ser una ruta absoluta")
    migration = data.get("migration")
    if migration is not None:
        metadata = _object(migration, "migration")
        if set(metadata) - {"imported_from"}:
            raise ValidationError("migration contiene claves desconocidas")
        imported_from = metadata.get("imported_from")
        if imported_from is not None and (
            not isinstance(imported_from, int) or isinstance(imported_from, bool) or imported_from < 1
        ):
            raise ValidationError("migration.imported_from no válido")


def validate_admin(data: Mapping[str, object]) -> None:
    admin = _object(data.get("admin"), "admin")
    if set(admin) - {"user", "email"}:
        raise ValidationError("admin contiene claves desconocidas")
    user = _string(admin.get("user"), "admin.user")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", user):
        raise ValidationError("admin.user no es válido")
    _string(admin.get("email"), "admin.email")


def validate_storage(data: Mapping[str, object]) -> None:
    storage = _object(data.get("storage"), "storage")
    _exact_keys(storage, {"mode", "active_backend", "pinned", "nas_mount", "nas_root", "backup_root"}, "storage")
    if storage["mode"] not in {"auto", "local", "hybrid"}:
        raise ValidationError("storage.mode no válido")
    if storage["active_backend"] not in {"unknown", "local", "nas"}:
        raise ValidationError("storage.active_backend no válido")
    _boolean(storage["pinned"], "storage.pinned")
    for key in ("nas_mount", "nas_root", "backup_root"):
        _string(storage[key], f"storage.{key}")


def validate_backup(data: Mapping[str, object]) -> None:
    backup = _object(data.get("backup"), "backup")
    _exact_keys(backup, {"backend", "restic_repository", "restic_password_file", "verify_after_backup"}, "backup")
    if backup["backend"] not in {"filesystem", "restic"}:
        raise ValidationError("backup.backend no válido")
    _string(backup["restic_repository"], "backup.restic_repository")
    _string(backup["restic_password_file"], "backup.restic_password_file")
    _boolean(backup["verify_after_backup"], "backup.verify_after_backup")


def validate_network(data: Mapping[str, object]) -> None:
    network = _object(data.get("network"), "network")
    _exact_keys(network, {"server_ip", "proxy_name", "proxy_subnet", "lan_subnet"}, "network")
    for key in ("server_ip", "proxy_name", "proxy_subnet", "lan_subnet"):
        _string(network[key], f"network.{key}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", str(network["proxy_name"])):
        raise ValidationError("network.proxy_name no válido")
    duckdns = _object(data.get("duckdns"), "duckdns")
    _exact_keys(duckdns, {"base_domain", "enabled"}, "duckdns")
    _string(duckdns["base_domain"], "duckdns.base_domain")
    _boolean(duckdns["enabled"], "duckdns.enabled")


def validate_schedules(data: Mapping[str, object]) -> None:
    schedules = _object(data.get("schedules"), "schedules")
    _exact_keys(
        schedules,
        {"backup_days", "backup_time", "system_update_day", "system_update_time", "retention"},
        "schedules",
    )
    days = schedules["backup_days"]
    if not isinstance(days, list) or not days or not all(isinstance(day, str) for day in days) or not set(days) <= VALID_DAYS:
        raise ValidationError("schedules.backup_days no válido")
    if schedules["system_update_day"] not in VALID_DAYS:
        raise ValidationError("schedules.system_update_day no válido")
    backup_time = _string(schedules["backup_time"], "schedules.backup_time")
    update_time = _string(schedules["system_update_time"], "schedules.system_update_time")
    if not TIME_RE.fullmatch(backup_time) or not TIME_RE.fullmatch(update_time):
        raise ValidationError("Hora programada no válida")
    retention = schedules["retention"]
    if not isinstance(retention, int) or isinstance(retention, bool) or not 1 <= retention <= 100:
        raise ValidationError("schedules.retention debe estar entre 1 y 100")


def _validate_application(app_id: str, value: object) -> None:
    if not APP_ID_RE.fullmatch(app_id):
        raise ValidationError(f"ID de aplicación no válido: {app_id}")
    app = _object(value, f"apps.{app_id}")
    allowed = {"selected", "version", "domain", "access", "uses_nas", "storage_paths", "features"}
    if set(app) - allowed:
        raise ValidationError(f"apps.{app_id} contiene claves desconocidas")
    if "selected" not in app or not isinstance(app["selected"], bool):
        raise ValidationError(f"apps.{app_id}.selected debe ser booleano")
    for key in ("version", "domain"):
        if key in app:
            _string(app[key], f"apps.{app_id}.{key}")
    if "uses_nas" in app:
        _boolean(app["uses_nas"], f"apps.{app_id}.uses_nas")
    if app.get("access", "none") not in {"public", "lan", "none"}:
        raise ValidationError(f"apps.{app_id}.access no válido")
    features = app.get("features", [])
    if not isinstance(features, list) or not all(isinstance(feature, str) for feature in features):
        raise ValidationError(f"apps.{app_id}.features debe ser una lista de identificadores")
    if len(features) != len(set(features)):
        raise ValidationError(f"apps.{app_id}.features no puede contener duplicados")
    for feature in features:
        if not APP_ID_RE.fullmatch(feature):
            raise ValidationError(f"Feature no válida en apps.{app_id}: {feature!r}")
    paths = app.get("storage_paths", {})
    if not _is_object(paths):
        raise ValidationError(f"apps.{app_id}.storage_paths debe ser un objeto")
    for item, path in paths.items():
        if not APP_ID_RE.fullmatch(item) or not isinstance(path, str) or not path.startswith("/"):
            raise ValidationError(f"Ruta persistente no válida en {app_id}/{item}")


def validate_applications(data: Mapping[str, object]) -> None:
    apps = _object(data.get("apps"), "apps")
    for app_id, app in apps.items():
        _validate_application(app_id, app)


def validate_config(data: JsonObject | Mapping[str, object]) -> None:
    root = _object(data, "config")
    validate_root(root)
    validate_admin(root)
    validate_storage(root)
    validate_backup(root)
    validate_network(root)
    validate_schedules(root)
    validate_applications(root)
