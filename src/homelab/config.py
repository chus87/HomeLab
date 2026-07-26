from __future__ import annotations

import json
import os
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import cast

from .atomic import atomic_write_json
from .config_migrations import CURRENT_CONFIG_SCHEMA, migrate_config as run_migrations
from .config_validation import validate_config
from .errors import ConfigurationError
from .locks import file_lock
from .models.configuration import HomelabSettings, settings_from_json, settings_to_json
from .paths import ensure_not_symlink
from .types import JsonObject

CONFIG_SCHEMA_VERSION = CURRENT_CONFIG_SCHEMA
ConfigMutator = Callable[[JsonObject], JsonObject]


def default_config(user: str, home: Path) -> JsonObject:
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


def migrate_config(data: JsonObject, user: str, home: Path) -> JsonObject:
    return run_migrations(data, user, home, default_config)


def _json_object(value: object, *, label: str) -> JsonObject:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ConfigurationError(f"{label} debe contener un objeto")
    return cast(JsonObject, value)


class ConfigStore:
    def __init__(self, path: Path, user: str, home: Path) -> None:
        self.path = path
        self.user = user
        self.home = home
        self.lock_path = path.with_suffix(path.suffix + ".lock")
        self.data: JsonObject = {}

    def _read_unlocked(self) -> JsonObject:
        if not self.path.exists():
            return default_config(self.user, self.home)
        try:
            loaded: object = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"No se puede leer {self.path}: {exc}") from exc
        return _json_object(loaded, label="config.json")

    def load(self) -> JsonObject:
        ensure_not_symlink(self.path, label="configuración")
        with file_lock(self.lock_path):
            existed = self.path.exists()
            original = self._read_unlocked()
            migrated = migrate_config(original, self.user, self.home)
            validate_config(migrated)
            if not existed or migrated != original:
                if existed:
                    backup = self.path.with_name(f"{self.path.name}.before-v{CONFIG_SCHEMA_VERSION}")
                    if not backup.exists():
                        backup.write_bytes(self.path.read_bytes())
                        os.chmod(backup, 0o600)
                atomic_write_json(self.path, migrated)
            self.data = deepcopy(migrated)
            return deepcopy(self.data)

    def load_settings(self) -> HomelabSettings:
        return settings_from_json(self.load())

    def save(self, data: JsonObject) -> None:
        validate_config(data)
        with file_lock(self.lock_path):
            atomic_write_json(self.path, data)
        self.data = deepcopy(data)

    def save_settings(self, settings: HomelabSettings) -> None:
        self.save(settings_to_json(settings))

    def update(self, mutator: ConfigMutator) -> JsonObject:
        with file_lock(self.lock_path):
            current = migrate_config(self._read_unlocked(), self.user, self.home)
            updated = mutator(deepcopy(current))
            validate_config(updated)
            atomic_write_json(self.path, updated)
            self.data = deepcopy(updated)
            return deepcopy(updated)

    def update_settings(self, mutator: Callable[[HomelabSettings], HomelabSettings]) -> HomelabSettings:
        with file_lock(self.lock_path):
            current = migrate_config(self._read_unlocked(), self.user, self.home)
            updated = mutator(settings_from_json(current))
            serialized = settings_to_json(updated)
            validate_config(serialized)
            atomic_write_json(self.path, serialized)
            self.data = deepcopy(serialized)
            return updated
