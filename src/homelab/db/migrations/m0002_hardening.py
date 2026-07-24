from __future__ import annotations

import sqlite3


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}


def apply(connection: sqlite3.Connection) -> None:
    operation_columns = _columns(connection, "operations")
    additions = {
        "owner_pid": "INTEGER",
        "boot_id": "TEXT",
        "hostname": "TEXT",
        "heartbeat_at": "TEXT",
    }
    for name, kind in additions.items():
        if name not in operation_columns:
            connection.execute(f"ALTER TABLE operations ADD COLUMN {name} {kind}")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_operations_status_heartbeat ON operations(status, heartbeat_at)"
    )
    connection.execute(
        """CREATE TABLE IF NOT EXISTS backup_repositories (
            repository TEXT PRIMARY KEY,
            backend TEXT NOT NULL,
            repository_id TEXT NOT NULL,
            mountpoint TEXT NOT NULL DEFAULT '',
            filesystem TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            verified_at TEXT NOT NULL
        )"""
    )
