from __future__ import annotations

import sqlite3
from collections.abc import Callable

from ...models import ResticRepositoryRecord


class ResticRepositories:
    def __init__(self, connection: sqlite3.Connection, clock: Callable[[], str]) -> None:
        self.connection = connection
        self.clock = clock

    def get(self, repository: str) -> ResticRepositoryRecord | None:
        row = self.connection.execute(
            "SELECT * FROM backup_repositories WHERE repository=?", (repository,)
        ).fetchone()
        return ResticRepositoryRecord.from_mapping(dict(row)) if row else None

    def record(
        self,
        repository: str,
        *,
        backend: str,
        repository_id: str,
        mountpoint: str = "",
        filesystem: str = "",
    ) -> None:
        stamp = self.clock()
        self.connection.execute(
            """INSERT INTO backup_repositories(repository,backend,repository_id,mountpoint,filesystem,created_at,verified_at)
            VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(repository) DO UPDATE SET
                backend=excluded.backend,repository_id=excluded.repository_id,mountpoint=excluded.mountpoint,
                filesystem=excluded.filesystem,verified_at=excluded.verified_at""",
            (repository, backend, repository_id, mountpoint, filesystem, stamp, stamp),
        )
        self.connection.commit()
