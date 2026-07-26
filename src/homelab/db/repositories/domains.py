from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping

from ...models import ManagedDnsRecord, ManagedProxyHost
from ..unit_of_work import TransactionManager, UnitOfWork


class DomainsRepository:
    def __init__(
        self,
        connection: sqlite3.Connection,
        clock: Callable[[], str],
        transactions: TransactionManager | None = None,
    ) -> None:
        self.connection = connection
        self.clock = clock
        self.transactions = transactions or TransactionManager.for_connection(connection)

    def dns(self) -> tuple[ManagedDnsRecord, ...]:
        return tuple(
            ManagedDnsRecord.from_mapping(dict(row))
            for row in self.connection.execute("SELECT * FROM managed_dns ORDER BY domain")
        )

    def restore_dns(self, snapshot: Mapping[str, Mapping[str, object]]) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute("DELETE FROM managed_dns")
            self.connection.executemany(
                "INSERT INTO managed_dns(domain,app_id,address,updated_at) VALUES(?,?,?,?)",
                (
                    (domain, str(item["app_id"]), str(item["address"]), str(item.get("updated_at") or self.clock()))
                    for domain, item in snapshot.items()
                ),
            )
            uow.commit()

    def set_dns(self, domain: str, app_id: str, address: str) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "INSERT INTO managed_dns(domain,app_id,address,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(domain) DO UPDATE SET app_id=excluded.app_id,address=excluded.address,updated_at=excluded.updated_at",
                (domain, app_id, address, self.clock()),
            )
            uow.commit()

    def remove_dns(self, domain: str) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute("DELETE FROM managed_dns WHERE domain=?", (domain,))
            uow.commit()

    def proxy_hosts(self) -> tuple[ManagedProxyHost, ...]:
        return tuple(
            ManagedProxyHost.from_mapping(dict(row))
            for row in self.connection.execute("SELECT * FROM managed_proxy_hosts ORDER BY app_id")
        )

    def restore_proxy_hosts(self, snapshot: Mapping[str, Mapping[str, object]]) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute("DELETE FROM managed_proxy_hosts")
            self.connection.executemany(
                "INSERT INTO managed_proxy_hosts(app_id,domain,remote_id,certificate_id,updated_at) VALUES(?,?,?,?,?)",
                (
                    (
                        app_id, str(item["domain"]), item.get("remote_id"), item.get("certificate_id"),
                        str(item.get("updated_at") or self.clock()),
                    )
                    for app_id, item in snapshot.items()
                ),
            )
            uow.commit()

    def set_proxy(
        self,
        app_id: str,
        domain: str,
        remote_id: int | None,
        certificate_id: int | None,
    ) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute(
                "INSERT INTO managed_proxy_hosts(app_id,domain,remote_id,certificate_id,updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(app_id) DO UPDATE SET domain=excluded.domain,remote_id=excluded.remote_id,"
                "certificate_id=excluded.certificate_id,updated_at=excluded.updated_at",
                (app_id, domain, remote_id, certificate_id, self.clock()),
            )
            uow.commit()

    def remove_proxy(self, app_id: str) -> None:
        with UnitOfWork(self.transactions) as uow:
            self.connection.execute("DELETE FROM managed_proxy_hosts WHERE app_id=?", (app_id,))
            uow.commit()
