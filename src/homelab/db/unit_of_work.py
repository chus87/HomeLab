from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from types import TracebackType
from typing import ClassVar


@dataclass(slots=True)
class TransactionManager:
    """Coordina transacciones y savepoints sobre una conexión SQLite.

    Todos los repositorios que comparten una conexión obtienen el mismo gestor.
    De este modo, una operación de repositorio puede abrir su propia unidad de
    trabajo sin confirmar accidentalmente una transacción exterior.
    """

    connection: sqlite3.Connection
    _stack: list[str | None] = field(default_factory=list)
    _sequence: int = 0

    _registry: ClassVar[dict[int, "TransactionManager"]] = {}

    @classmethod
    def for_connection(cls, connection: sqlite3.Connection) -> "TransactionManager":
        key = id(connection)
        current = cls._registry.get(key)
        if current is None or current.connection is not connection:
            current = cls(connection)
            cls._registry[key] = current
        return current

    @classmethod
    def release(cls, connection: sqlite3.Connection) -> None:
        key = id(connection)
        current = cls._registry.get(key)
        if current is not None and current.connection is connection:
            cls._registry.pop(key, None)

    @property
    def active(self) -> bool:
        return bool(self._stack)

    def begin(self, *, immediate: bool) -> str | None:
        owns_root_transaction = not self._stack and not self.connection.in_transaction
        if owns_root_transaction:
            self.connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            token: str | None = None
        else:
            self._sequence += 1
            token = f"homelab_uow_{self._sequence}"
            self.connection.execute(f'SAVEPOINT "{token}"')
        self._stack.append(token)
        return token

    def commit(self, token: str | None) -> None:
        self._require_top(token)
        if token is None:
            self.connection.commit()
        else:
            self.connection.execute(f'RELEASE SAVEPOINT "{token}"')
        self._stack.pop()

    def rollback(self, token: str | None) -> None:
        self._require_top(token)
        if token is None:
            self.connection.rollback()
        else:
            self.connection.execute(f'ROLLBACK TO SAVEPOINT "{token}"')
            self.connection.execute(f'RELEASE SAVEPOINT "{token}"')
        self._stack.pop()

    def _require_top(self, token: str | None) -> None:
        if not self._stack or self._stack[-1] != token:
            raise RuntimeError("Las unidades de trabajo deben cerrarse en orden LIFO")


class UnitOfWork:
    def __init__(
        self,
        connection_or_manager: sqlite3.Connection | TransactionManager,
        *,
        immediate: bool = True,
    ) -> None:
        self.transactions = (
            connection_or_manager
            if isinstance(connection_or_manager, TransactionManager)
            else TransactionManager.for_connection(connection_or_manager)
        )
        self.connection = self.transactions.connection
        self.immediate = immediate
        self._committed = False
        self._active = False
        self._token: str | None = None

    def __enter__(self) -> "UnitOfWork":
        if self._active:
            raise RuntimeError("La unidad de trabajo ya está activa")
        self._committed = False
        self._token = self.transactions.begin(immediate=self.immediate)
        self._active = True
        return self

    def commit(self) -> None:
        if not self._active:
            raise RuntimeError("La unidad de trabajo no está activa")
        self.transactions.commit(self._token)
        self._committed = True
        self._active = False

    def rollback(self) -> None:
        if self._active:
            self.transactions.rollback(self._token)
            self._active = False

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is not None or not self._committed:
            self.rollback()
