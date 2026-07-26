from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping

from ...models import InstalledApplication
from ...types import JsonObject
from ..unit_of_work import TransactionManager, UnitOfWork


class ApplicationsRepository:
    def __init__(
        self,
        connection: sqlite3.Connection,
        clock: Callable[[], str],
        transactions: TransactionManager | None = None,
    ) -> None:
        self.connection = connection
        self.clock = clock
        self.transactions = transactions or TransactionManager.for_connection(connection)

    def get(self, app_id: str) -> InstalledApplication | None:
        row = self.connection.execute("SELECT * FROM applications WHERE app_id=?", (app_id,)).fetchone()
        return InstalledApplication.from_mapping(dict(row)) if row else None

    def list(self) -> tuple[InstalledApplication, ...]:
        rows = self.connection.execute("SELECT * FROM applications ORDER BY app_id").fetchall()
        return tuple(InstalledApplication.from_mapping(dict(row)) for row in rows)

    def upsert(
        self,
        app_id: str,
        *,
        version: str,
        enabled: bool,
        uses_nas: bool,
        module_schema: int,
        module_checksum: str,
        storage_paths: Mapping[str, str],
        image_lock: list[JsonObject],
    ) -> None:
        existing = self.get(app_id)
        stamp = self.clock()
        installed_at = existing.installed_at if existing else stamp
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                """INSERT INTO applications(
                    app_id,version,enabled,uses_nas,module_schema,module_checksum,storage_json,image_lock_json,installed_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(app_id) DO UPDATE SET
                    version=excluded.version,enabled=excluded.enabled,uses_nas=excluded.uses_nas,
                    module_schema=excluded.module_schema,module_checksum=excluded.module_checksum,
                    storage_json=excluded.storage_json,image_lock_json=excluded.image_lock_json,updated_at=excluded.updated_at""",
                (
                    app_id,
                    version,
                    int(enabled),
                    int(uses_nas),
                    module_schema,
                    module_checksum,
                    json.dumps(dict(storage_paths), sort_keys=True),
                    json.dumps(image_lock, sort_keys=True),
                    installed_at,
                    stamp,
                ),
            )
            uow.commit()

    def set_enabled(self, app_id: str, enabled: bool) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "UPDATE applications SET enabled=?,updated_at=? WHERE app_id=?",
                (int(enabled), self.clock(), app_id),
            )
            uow.commit()

    def restore(self, app_id: str, snapshot: Mapping[str, object] | None) -> None:
        columns = (
            "app_id", "version", "enabled", "uses_nas", "module_schema", "module_checksum",
            "storage_json", "image_lock_json", "installed_at", "updated_at", "last_backup",
            "last_backup_path", "last_backup_id", "last_restore", "last_restore_source", "last_restore_version",
        )
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute("DELETE FROM applications WHERE app_id=?", (app_id,))
            if snapshot is not None:
                values = dict(snapshot)
                values["app_id"] = app_id
                values["enabled"] = int(bool(values.get("enabled", True)))
                values["uses_nas"] = int(bool(values.get("uses_nas", False)))
                values["storage_json"] = json.dumps(values.get("storage_paths", {}), sort_keys=True)
                values["image_lock_json"] = json.dumps(values.get("image_lock", []), sort_keys=True)
                placeholders = ",".join("?" for _ in columns)
                self.connection.execute(
                    f"INSERT INTO applications({','.join(columns)}) VALUES({placeholders})",
                    tuple(values.get(column) for column in columns),
                )
            uow.commit()
