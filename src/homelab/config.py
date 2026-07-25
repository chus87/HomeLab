from __future__ import annotations

import json
import os
import re
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

from .errors import ConfigurationError, ValidationError
from .locks import file_lock
from .paths import ensure_not_symlink

CONFIG_SCHEMA_VERSION = 4
APP_ID_RE = re.compile(r"^[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?$")
TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


def default_config(user: str, home: Path) -> dict[str, Any]:
    return {
        "schema_version": CONFIG_SCHEMA_VERSION,
        "user": user,
        "timezone": "Europe/Madrid",
        "local_root": str(home / "dockers"),
        "admin": {"user": "admin", "email": ""},
        "storage": {
            "mode": "auto",
            "active_backend": "unknown",
            "pinned": False,
            "nas_mount": "",
            "nas_root": "",
            "backup_root": "",
        },
        "backup": {
            "backend": "filesystem",
            "restic_repository": "",
            "restic_password_file": "",
            "verify_after_backup": True,
        },
        "network": {
            "server_ip": "",
            "proxy_name": "proxy",
            "proxy_subnet": "172.30.0.0/24",
            "lan_subnet": "",
        },
        "duckdns": {"base_domain": "", "enabled": False},
        "schedules": {
            "backup_days": ["Tue", "Fri"],
            "backup_time": "03:00",
            "system_update_day": "Sun",
            "system_update_time": "04:00",
            "retention": 3,
        },
        "apps": {},
    }


def _merge_defaults(value: Any, defaults: Any) -> Any:
    if isinstance(defaults, dict):
        current = value if isinstance(value, dict) else {}
        return {key: _merge_defaults(current.get(key), item) for key, item in defaults.items()} | {
            key: deepcopy(item) for key, item in current.items() if key not in defaults
        }
    return deepcopy(defaults if value is None else value)


def migrate_config(data: dict[str, Any], user: str, home: Path) -> dict[str, Any]:
    version = data.get("schema_version", 1)
    if not isinstance(version, int) or version > CONFIG_SCHEMA_VERSION:
        raise ConfigurationError(f"La configuración usa un esquema futuro o inválido: {version}")
    migrated = _merge_defaults(data, default_config(user, home))
    migrated["schema_version"] = CONFIG_SCHEMA_VERSION
    migrated["user"] = str(migrated.get("user") or user)
    if version <= 3:
        migrated.setdefault("migration", {})
        migrated["migration"]["imported_from"] = version
    return migrated


def _expect_type(value: Any, expected: type | tuple[type, ...], label: str) -> None:
    if not isinstance(value, expected):
        raise ValidationError(f"{label}: tipo no válido")


def validate_config(data: dict[str, Any]) -> None:
    allowed_root = {
        "schema_version", "user", "timezone", "local_root", "admin", "storage", "backup",
        "network", "duckdns", "schedules", "apps", "migration",
    }
    unknown = set(data) - allowed_root
    if unknown:
        raise ValidationError(f"Claves desconocidas en config.json: {', '.join(sorted(unknown))}")
    if data.get("schema_version") != CONFIG_SCHEMA_VERSION:
        raise ValidationError(f"schema_version debe ser {CONFIG_SCHEMA_VERSION}")
    for key in ("user", "timezone", "local_root"):
        _expect_type(data.get(key), str, key)
    if not str(data["local_root"]).startswith("/"):
        raise ValidationError("local_root debe ser una ruta absoluta")
    admin = data.get("admin")
    _expect_type(admin, dict, "admin")
    if set(admin) - {"user", "email"}:
        raise ValidationError("admin contiene claves desconocidas")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(admin.get("user", ""))):
        raise ValidationError("admin.user no es válido")
    _expect_type(admin.get("email"), str, "admin.email")
    storage = data.get("storage")
    _expect_type(storage, dict, "storage")
    required_storage = {"mode", "active_backend", "pinned", "nas_mount", "nas_root", "backup_root"}
    if set(storage) != required_storage:
        raise ValidationError("storage no contiene exactamente las claves esperadas")
    if storage["mode"] not in {"auto", "local", "hybrid"}:
        raise ValidationError("storage.mode no válido")
    if storage["active_backend"] not in {"unknown", "local", "nas"}:
        raise ValidationError("storage.active_backend no válido")
    _expect_type(storage["pinned"], bool, "storage.pinned")
    for key in ("nas_mount", "nas_root", "backup_root"):
        _expect_type(storage[key], str, f"storage.{key}")
    backup = data.get("backup")
    _expect_type(backup, dict, "backup")
    required_backup = {"backend", "restic_repository", "restic_password_file", "verify_after_backup"}
    if set(backup) != required_backup:
        raise ValidationError("backup no contiene exactamente las claves esperadas")
    if backup["backend"] not in {"filesystem", "restic"}:
        raise ValidationError("backup.backend no válido")
    _expect_type(backup["verify_after_backup"], bool, "backup.verify_after_backup")
    network = data.get("network")
    _expect_type(network, dict, "network")
    required_network = {"server_ip", "proxy_name", "proxy_subnet", "lan_subnet"}
    if set(network) != required_network:
        raise ValidationError("network no contiene exactamente las claves esperadas")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", str(network["proxy_name"])):
        raise ValidationError("network.proxy_name no válido")
    duckdns = data.get("duckdns")
    _expect_type(duckdns, dict, "duckdns")
    if set(duckdns) != {"base_domain", "enabled"}:
        raise ValidationError("duckdns no contiene exactamente las claves esperadas")
    _expect_type(duckdns["enabled"], bool, "duckdns.enabled")
    schedules = data.get("schedules")
    _expect_type(schedules, dict, "schedules")
    required_schedules = {"backup_days", "backup_time", "system_update_day", "system_update_time", "retention"}
    if set(schedules) != required_schedules:
        raise ValidationError("schedules no contiene exactamente las claves esperadas")
    valid_days = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
    if not isinstance(schedules["backup_days"], list) or not schedules["backup_days"] or not set(schedules["backup_days"]) <= valid_days:
        raise ValidationError("schedules.backup_days no válido")
    if schedules["system_update_day"] not in valid_days:
        raise ValidationError("schedules.system_update_day no válido")
    if not TIME_RE.fullmatch(str(schedules["backup_time"])) or not TIME_RE.fullmatch(str(schedules["system_update_time"])):
        raise ValidationError("Hora programada no válida")
    if not isinstance(schedules["retention"], int) or not 1 <= schedules["retention"] <= 100:
        raise ValidationError("schedules.retention debe estar entre 1 y 100")
    apps = data.get("apps")
    _expect_type(apps, dict, "apps")
    for app_id, app in apps.items():
        if not APP_ID_RE.fullmatch(app_id):
            raise ValidationError(f"ID de aplicación no válido: {app_id}")
        _expect_type(app, dict, f"apps.{app_id}")
        allowed = {"selected", "version", "domain", "access", "uses_nas", "storage_paths", "features"}
        if set(app) - allowed:
            raise ValidationError(f"apps.{app_id} contiene claves desconocidas")
        if "selected" not in app or not isinstance(app["selected"], bool):
            raise ValidationError(f"apps.{app_id}.selected debe ser booleano")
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
        if not isinstance(paths, dict):
            raise ValidationError(f"apps.{app_id}.storage_paths debe ser un objeto")
        for item, path in paths.items():
            if not APP_ID_RE.fullmatch(item) or not isinstance(path, str) or not path.startswith("/"):
                raise ValidationError(f"Ruta persistente no válida en {app_id}/{item}")


def atomic_write_json(path: Path, data: dict[str, Any], mode: int = 0o600) -> None:
    ensure_not_symlink(path, label="fichero gestionado")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
        directory_fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temp.unlink(missing_ok=True)


class ConfigStore:
    def __init__(self, path: Path, user: str, home: Path) -> None:
        self.path = path
        self.user = user
        self.home = home
        self.lock_path = path.with_suffix(path.suffix + ".lock")
        self.data: dict[str, Any] = {}

    def load(self) -> dict[str, Any]:
        ensure_not_symlink(self.path, label="configuración")
        with file_lock(self.lock_path):
            if not self.path.exists():
                self.data = default_config(self.user, self.home)
                validate_config(self.data)
                atomic_write_json(self.path, self.data)
                return deepcopy(self.data)
            try:
                original = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigurationError(f"No se puede leer {self.path}: {exc}") from exc
            if not isinstance(original, dict):
                raise ConfigurationError("config.json debe contener un objeto")
            migrated = migrate_config(original, self.user, self.home)
            validate_config(migrated)
            if migrated != original:
                backup = self.path.with_name(f"{self.path.name}.before-v4")
                if not backup.exists():
                    backup.write_bytes(self.path.read_bytes())
                    os.chmod(backup, 0o600)
                atomic_write_json(self.path, migrated)
            self.data = migrated
            return deepcopy(self.data)

    def save(self, data: dict[str, Any]) -> None:
        validate_config(data)
        with file_lock(self.lock_path):
            atomic_write_json(self.path, data)
        self.data = deepcopy(data)

    def update(self, mutator) -> dict[str, Any]:
        with file_lock(self.lock_path):
            current = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else default_config(self.user, self.home)
            current = migrate_config(current, self.user, self.home)
            updated = mutator(deepcopy(current))
            validate_config(updated)
            atomic_write_json(self.path, updated)
            self.data = deepcopy(updated)
            return deepcopy(updated)
