from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from ...errors import ConfigurationError
from .m0001_initial import apply as apply_0001
from .m0002_hardening import apply as apply_0002
from .m0003_operation_history import apply as apply_0003

SCHEMA_VERSION = 3
MIGRATIONS = ((1, apply_0001), (2, apply_0002), (3, apply_0003))


def _current_version(connection: sqlite3.Connection) -> int:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    row = connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(row[0]) if row else 0


def _backup_database(connection: sqlite3.Connection, path: Path, current: int) -> Path | None:
    if current <= 0 or not path.exists() or path.stat().st_size == 0:
        return None
    target = path.with_name(f"{path.name}.before-schema-{current}-to-{SCHEMA_VERSION}")
    if target.exists():
        return target
    backup = sqlite3.connect(target)
    try:
        connection.backup(backup)
        backup.commit()
    finally:
        backup.close()
    os.chmod(target, 0o600)
    return target


def apply_migrations(connection: sqlite3.Connection, path: Path) -> int:
    current = _current_version(connection)
    if current > SCHEMA_VERSION:
        raise ConfigurationError(
            f"La base de estado usa el esquema {current}, más nuevo que el soportado ({SCHEMA_VERSION})"
        )
    if current < SCHEMA_VERSION:
        _backup_database(connection, path, current)
    for version, migration in MIGRATIONS:
        if version <= current:
            continue
        try:
            connection.execute("BEGIN IMMEDIATE")
            migration(connection)
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES(?, datetime('now'))", (version,)
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        current = version
    return current
