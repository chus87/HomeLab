from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Mapping

from ...models import BackupRecord
from ..unit_of_work import TransactionManager, UnitOfWork


class BackupsRepository:
    def __init__(
        self,
        connection: sqlite3.Connection,
        clock: Callable[[], str],
        transactions: TransactionManager | None = None,
    ) -> None:
        self.connection = connection
        self.clock = clock
        self.transactions = transactions or TransactionManager.for_connection(connection)

    def get(self, backup_id: str) -> BackupRecord | None:
        row = self.connection.execute("SELECT * FROM backups WHERE backup_id=?", (backup_id,)).fetchone()
        return BackupRecord.from_mapping(dict(row)) if row else None

    def record_health(
        self,
        app_id: str,
        strategy: str,
        status: str,
        duration_ms: int,
        attempts: int,
        detail: str = "",
    ) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "INSERT INTO healthchecks(app_id,checked_at,strategy,status,duration_ms,attempts,detail) VALUES(?,?,?,?,?,?,?)",
                (app_id, self.clock(), strategy, status, duration_ms, attempts, detail),
            )
            uow.commit()

    def record(
        self,
        backup_id: str,
        app_id: str,
        backend: str,
        path: str,
        version: str,
        consistency: str,
        status: str,
        manifest: Mapping[str, object],
        verified: bool = False,
    ) -> None:
        stamp = self.clock()
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                """INSERT INTO backups(backup_id,app_id,backend,path,version,consistency,status,created_at,verified_at,manifest_json)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(backup_id) DO UPDATE SET
                    status=excluded.status,verified_at=excluded.verified_at,manifest_json=excluded.manifest_json""",
                (
                    backup_id, app_id, backend, path, version, consistency, status, stamp,
                    stamp if verified else None, json.dumps(dict(manifest), sort_keys=True),
                ),
            )
            if status == "succeeded":
                self.connection.execute(
                    "UPDATE applications SET last_backup=?,last_backup_path=?,last_backup_id=? WHERE app_id=?",
                    (stamp, path, backup_id, app_id),
                )
            uow.commit()

    def begin_restore(self, app_id: str, source: str, safety_backup_id: str | None = None) -> str:
        restore_id = f"restore-{uuid.uuid4().hex}"
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "INSERT INTO restores(restore_id,app_id,source,status,started_at,safety_backup_id) VALUES(?,?,?,?,?,?)",
                (restore_id, app_id, source, "running", self.clock(), safety_backup_id),
            )
            uow.commit()
        return restore_id

    def finish_restore(
        self,
        restore_id: str,
        status: str,
        detail: str = "",
        rollback_status: str | None = None,
    ) -> None:
        row = self.connection.execute(
            "SELECT app_id,source FROM restores WHERE restore_id=?", (restore_id,)
        ).fetchone()
        with UnitOfWork(self.transactions) as uow:
            stamp = self.clock()
            self.connection.execute(
                "UPDATE restores SET status=?,finished_at=?,detail=?,rollback_status=? WHERE restore_id=?",
                (status, stamp, detail, rollback_status, restore_id),
            )
            if row and status == "succeeded":
                self.connection.execute(
                    "UPDATE applications SET last_restore=?,last_restore_source=? WHERE app_id=?",
                    (stamp, row["source"], row["app_id"]),
                )
            uow.commit()
