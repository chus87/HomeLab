from __future__ import annotations

import json
import os
import socket
import sqlite3
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path

from ...models import OperationRecord, OperationStep
from ..unit_of_work import TransactionManager, UnitOfWork


def current_boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class OperationsRepository:
    def __init__(
        self,
        connection: sqlite3.Connection,
        clock: Callable[[], str],
        *,
        boot_id: str | None = None,
        hostname: str | None = None,
        transactions: TransactionManager | None = None,
    ) -> None:
        self.connection = connection
        self.clock = clock
        self.boot_id = current_boot_id() if boot_id is None else boot_id
        self.hostname = socket.gethostname() if hostname is None else hostname
        self.transactions = transactions or TransactionManager.for_connection(connection)

    def _alive(self, row: sqlite3.Row) -> bool:
        owner_pid = int(row["owner_pid"] or 0)
        row_boot = str(row["boot_id"] or "")
        row_host = str(row["hostname"] or "")
        if row_host and row_host != self.hostname:
            return False
        if row_boot and self.boot_id and row_boot != self.boot_id:
            return False
        if owner_pid:
            return process_alive(owner_pid)
        heartbeat = str(row["heartbeat_at"] or row["started_at"] or "")
        try:
            return datetime.fromisoformat(heartbeat) > datetime.now().astimezone() - timedelta(minutes=5)
        except ValueError:
            return False

    def mark_abandoned(self) -> None:
        rows = self.connection.execute("SELECT * FROM operations WHERE status='running'").fetchall()
        abandoned = [str(row["operation_id"]) for row in rows if not self._alive(row)]
        if not abandoned:
            return
        stamp = self.clock()
        with UnitOfWork(self.transactions) as uow:
            self.connection.executemany(
                "UPDATE operations SET status='failed', finished_at=?, error_type='Interrupted', "
                "error_message='La ejecución anterior terminó sin cerrar la operación' WHERE operation_id=?",
                ((stamp, operation_id) for operation_id in abandoned),
            )
            uow.commit()

    def begin(
        self,
        command: str,
        *,
        plan: Mapping[str, object] | None = None,
        parent_operation_id: str | None = None,
        retry_of: str | None = None,
    ) -> str:
        operation_id = f"op-{uuid.uuid4().hex}"
        stamp = self.clock()
        preconditions = plan.get("preconditions") if plan else None
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                """INSERT INTO operations(
                    operation_id,command,status,started_at,owner_pid,boot_id,hostname,heartbeat_at,
                    plan_json,preconditions_json,parent_operation_id,retry_of
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    operation_id, command, "running", stamp, os.getpid(), self.boot_id, self.hostname, stamp,
                    json.dumps(plan, sort_keys=True) if plan else None,
                    json.dumps(preconditions, sort_keys=True) if preconditions else None,
                    parent_operation_id, retry_of,
                ),
            )
            uow.commit()
        return operation_id

    def heartbeat(self, operation_id: str) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "UPDATE operations SET heartbeat_at=?,owner_pid=?,boot_id=?,hostname=? WHERE operation_id=? AND status='running'",
                (self.clock(), os.getpid(), self.boot_id, self.hostname, operation_id),
            )
            uow.commit()

    def step(self, operation_id: str, app_id: str, step: str, status: str, detail: str = "") -> None:
        stamp = self.clock()
        finished = stamp if status in {"succeeded", "failed", "skipped"} else None
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                """INSERT INTO operation_steps(operation_id,app_id,step,status,detail,started_at,finished_at)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(operation_id,app_id,step) DO UPDATE SET
                    status=excluded.status,detail=excluded.detail,finished_at=excluded.finished_at""",
                (operation_id, app_id, step, status, detail, stamp, finished),
            )
            self.connection.execute(
                "UPDATE operations SET current_app=?,current_step=?,heartbeat_at=? WHERE operation_id=?",
                (app_id or None, step, stamp, operation_id),
            )
            uow.commit()

    def finish(
        self,
        operation_id: str,
        status: str,
        *,
        error_type: str | None = None,
        error_message: str | None = None,
        rollback_status: str | None = None,
    ) -> None:
        stamp = self.clock()
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "UPDATE operations SET status=?,finished_at=?,heartbeat_at=?,error_type=?,error_message=?,rollback_status=? WHERE operation_id=?",
                (status, stamp, stamp, error_type, error_message, rollback_status, operation_id),
            )
            uow.commit()

    def get(self, operation_id: str) -> OperationRecord | None:
        row = self.connection.execute("SELECT * FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
        return OperationRecord.from_mapping(dict(row)) if row else None

    def list(self, *, limit: int = 20, command: str | None = None) -> list[OperationRecord]:
        bounded = max(1, min(int(limit), 500))
        if command:
            rows = self.connection.execute(
                "SELECT * FROM operations WHERE command=? ORDER BY started_at DESC LIMIT ?", (command, bounded)
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM operations ORDER BY started_at DESC LIMIT ?", (bounded,)
            ).fetchall()
        return [OperationRecord.from_mapping(dict(row)) for row in rows]

    def steps(self, operation_id: str) -> list[OperationStep]:
        rows = self.connection.execute(
            "SELECT * FROM operation_steps WHERE operation_id=? ORDER BY started_at, app_id, step",
            (operation_id,),
        ).fetchall()
        return [OperationStep.from_mapping(dict(row)) for row in rows]

    def completed_apps(self, operation_id: str) -> set[str]:
        rows = self.connection.execute(
            """SELECT DISTINCT app_id FROM operation_steps
            WHERE operation_id=? AND app_id<>'' AND status IN ('succeeded','skipped')
              AND step IN ('commit','stop','apply')""",
            (operation_id,),
        ).fetchall()
        return {str(row[0]) for row in rows}

    def step_detail(self, operation_id: str, app_id: str, step: str) -> str | None:
        row = self.connection.execute(
            "SELECT detail FROM operation_steps WHERE operation_id=? AND app_id=? AND step=?",
            (operation_id, app_id, step),
        ).fetchone()
        return str(row[0]) if row and row[0] else None

    def resumable(self, command: str = "apply") -> OperationRecord | None:
        row = self.connection.execute(
            "SELECT * FROM operations WHERE command=? AND status IN ('failed','cancelled','partially_succeeded') "
            "ORDER BY started_at DESC LIMIT 1",
            (command,),
        ).fetchone()
        return OperationRecord.from_mapping(dict(row)) if row else None

    def mark_rolled_back(self, operation_id: str, rollback_operation_id: str) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "UPDATE operations SET status='rolled_back', rollback_status=? WHERE operation_id=?",
                (f"succeeded:{rollback_operation_id}", operation_id),
            )
            uow.commit()
