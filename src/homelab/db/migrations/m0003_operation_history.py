from __future__ import annotations

import sqlite3


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}


def apply(connection: sqlite3.Connection) -> None:
    operation_columns = _columns(connection, "operations")
    additions = {
        "plan_json": "TEXT",
        "preconditions_json": "TEXT",
        "parent_operation_id": "TEXT",
        "retry_of": "TEXT",
    }
    for name, kind in additions.items():
        if name not in operation_columns:
            connection.execute(f"ALTER TABLE operations ADD COLUMN {name} {kind}")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_operations_command_started ON operations(command, started_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_operations_parent ON operations(parent_operation_id)"
    )
