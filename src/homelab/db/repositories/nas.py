from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Sequence

from ...models import NasState
from ..unit_of_work import TransactionManager, UnitOfWork


class NasRepository:
    def __init__(
        self,
        connection: sqlite3.Connection,
        clock: Callable[[], str],
        transactions: TransactionManager | None = None,
    ) -> None:
        self.connection = connection
        self.clock = clock
        self.transactions = transactions or TransactionManager.for_connection(connection)

    def get(self) -> NasState:
        row = self.connection.execute("SELECT * FROM nas_state WHERE singleton=1").fetchone()
        return NasState.from_mapping(dict(row)) if row else NasState(False, None, None, ())

    def update(self, available: bool, stopped_apps: Sequence[str], detail: str = "") -> bool:
        current = self.get()
        changed = current.available != available
        stamp = self.clock()
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "UPDATE nas_state SET available=?,checked_at=?,last_change=CASE WHEN ? THEN ? ELSE last_change END,"
                "stopped_apps_json=? WHERE singleton=1",
                (int(available), stamp, int(changed), stamp, json.dumps(list(stopped_apps))),
            )
            if changed:
                self.connection.execute(
                    "INSERT INTO nas_events(occurred_at,available,detail) VALUES(?,?,?)",
                    (stamp, int(available), detail),
                )
            uow.commit()
        return changed
