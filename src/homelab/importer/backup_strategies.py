from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .models import ComposeAnalysis


class BackupStrategyKind(StrEnum):
    POSTGRES = "postgres"
    MYSQL = "mysql"
    MONGODB = "mongodb"
    SQLITE = "sqlite"
    FILESYSTEM = "filesystem"


@dataclass(frozen=True, slots=True)
class BackupStrategy:
    service: str
    kind: BackupStrategyKind
    backup_command: str
    restore_command: str
    online: bool


class BackupStrategyRegistry:
    @staticmethod
    def detect(analysis: ComposeAnalysis) -> tuple[BackupStrategy, ...]:
        result: list[BackupStrategy] = []
        for service in analysis.services:
            value = f"{service.name} {service.image}".lower()
            if "postgres" in value:
                result.append(BackupStrategy(service.name, BackupStrategyKind.POSTGRES, "pg_dumpall", "psql", True))
            elif any(item in value for item in ("mysql", "mariadb")):
                result.append(BackupStrategy(service.name, BackupStrategyKind.MYSQL, "mysqldump --all-databases", "mysql", True))
            elif "mongo" in value:
                result.append(BackupStrategy(service.name, BackupStrategyKind.MONGODB, "mongodump --archive", "mongorestore --archive", True))
            elif "sqlite" in value:
                result.append(BackupStrategy(service.name, BackupStrategyKind.SQLITE, "sqlite3 .backup", "sqlite3 .restore", False))
        if not result and analysis.storage:
            result.append(BackupStrategy("", BackupStrategyKind.FILESYSTEM, "btar", "buntar_restore", False))
        return tuple(result)
