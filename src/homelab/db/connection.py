from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from ..errors import ConfigurationError
from .schema import apply_migrations


def open_database(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ConfigurationError(f"Se rechaza un enlace simbólico como estado: {path}")
    connection = sqlite3.connect(path, timeout=30.0)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute("PRAGMA busy_timeout = 30000")
        apply_migrations(connection, path)
        os.chmod(path, 0o600)
    except BaseException:
        connection.close()
        raise
    return connection
