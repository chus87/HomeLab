from __future__ import annotations

import sqlite3
from types import TracebackType


class UnitOfWork:
    def __init__(self, connection: sqlite3.Connection, *, immediate: bool = True) -> None:
        self.connection = connection
        self.immediate = immediate
        self._committed = False
        self._active = False

    def __enter__(self) -> "UnitOfWork":
        self.connection.execute("BEGIN IMMEDIATE" if self.immediate else "BEGIN")
        self._active = True
        return self

    def commit(self) -> None:
        if not self._active:
            raise RuntimeError("La unidad de trabajo no está activa")
        self.connection.commit()
        self._committed = True
        self._active = False

    def rollback(self) -> None:
        if self._active:
            self.connection.rollback()
            self._active = False

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is not None or not self._committed:
            self.rollback()
