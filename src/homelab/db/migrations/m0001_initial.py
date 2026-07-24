from __future__ import annotations

import sqlite3


DDL = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS applications (
    app_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    uses_nas INTEGER NOT NULL DEFAULT 0,
    module_schema INTEGER,
    module_checksum TEXT,
    storage_json TEXT NOT NULL DEFAULT '{}',
    image_lock_json TEXT NOT NULL DEFAULT '[]',
    installed_at TEXT,
    updated_at TEXT,
    last_backup TEXT,
    last_backup_path TEXT,
    last_backup_id TEXT,
    last_restore TEXT,
    last_restore_source TEXT,
    last_restore_version TEXT
);
CREATE TABLE IF NOT EXISTS operations (
    operation_id TEXT PRIMARY KEY,
    command TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    current_app TEXT,
    current_step TEXT,
    error_type TEXT,
    error_message TEXT,
    rollback_status TEXT
);
CREATE TABLE IF NOT EXISTS operation_steps (
    operation_id TEXT NOT NULL,
    app_id TEXT NOT NULL DEFAULT '',
    step TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    PRIMARY KEY (operation_id, app_id, step),
    FOREIGN KEY (operation_id) REFERENCES operations(operation_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS healthchecks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    strategy TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    attempts INTEGER NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_healthchecks_app_time ON healthchecks(app_id, checked_at DESC);
CREATE TABLE IF NOT EXISTS backups (
    backup_id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL,
    backend TEXT NOT NULL,
    path TEXT NOT NULL,
    version TEXT,
    consistency TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    verified_at TEXT,
    manifest_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_backups_app_time ON backups(app_id, created_at DESC);
CREATE TABLE IF NOT EXISTS restores (
    restore_id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    safety_backup_id TEXT,
    rollback_status TEXT,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS nas_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    available INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT,
    last_change TEXT,
    stopped_apps_json TEXT NOT NULL DEFAULT '[]'
);
INSERT OR IGNORE INTO nas_state(singleton, available, stopped_apps_json) VALUES(1, 0, '[]');
CREATE TABLE IF NOT EXISTS nas_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    available INTEGER NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS managed_dns (
    domain TEXT PRIMARY KEY,
    app_id TEXT NOT NULL,
    address TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS managed_proxy_hosts (
    app_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    remote_id INTEGER,
    certificate_id INTEGER,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS system_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
"""


def apply(connection: sqlite3.Connection) -> None:
    for statement in (item.strip() for item in DDL.split(";") if item.strip()):
        connection.execute(statement)
