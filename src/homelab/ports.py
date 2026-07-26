from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

from .catalog import Catalog
from .models import BackupRecord, InstalledApplication
from .models.operation import OperationRecord, OperationStatus, OperationStep, StepStatus
from .runner import CommandResult
from .types import JsonObject


class PlanStateRepository(Protocol):
    def installed_application(self, app_id: str) -> InstalledApplication | None: ...

    def installed_applications(self) -> tuple[InstalledApplication, ...]: ...


class OperationRepository(PlanStateRepository, Protocol):
    def begin_operation(
        self,
        command: str,
        *,
        plan: Mapping[str, object] | None = None,
        parent_operation_id: str | None = None,
        retry_of: str | None = None,
    ) -> str: ...

    def heartbeat_operation(self, operation_id: str) -> None: ...

    def step(
        self,
        operation_id: str,
        app_id: str,
        step: str,
        status: StepStatus,
        detail: str = "",
    ) -> None: ...

    def finish_operation(
        self,
        operation_id: str,
        status: OperationStatus,
        *,
        error_type: str | None = None,
        error_message: str | None = None,
        rollback_status: str | None = None,
    ) -> None: ...

    def set_application_enabled(self, app_id: str, enabled: bool) -> None: ...

    def upsert_application(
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
    ) -> None: ...

    def restore_application(self, app_id: str, snapshot: Mapping[str, object] | None) -> None: ...


class OperationHistoryRepository(OperationRepository, Protocol):
    def operation(self, operation_id: str) -> OperationRecord | None: ...

    def operations(self, *, limit: int = 20, command: str | None = None) -> list[OperationRecord]: ...

    def operation_steps(self, operation_id: str) -> list[OperationStep]: ...

    def completed_operation_apps(self, operation_id: str) -> set[str]: ...

    def operation_step_detail(self, operation_id: str, app_id: str, step: str) -> str | None: ...

    def backup_record(self, backup_id: str) -> BackupRecord | None: ...

    def resumable_operation_record(self, command: str = "apply") -> OperationRecord | None: ...

    def mark_operation_rolled_back(self, operation_id: str, rollback_operation_id: str) -> None: ...


ConfigMutator = Callable[[JsonObject], JsonObject]


class ConfigurationRepository(Protocol):
    def load(self) -> JsonObject: ...

    def save(self, data: JsonObject) -> None: ...

    def update(self, mutator: ConfigMutator) -> JsonObject: ...


class ContainerRuntime(Protocol):
    def info_ok(self) -> bool: ...

    def ensure_network(self, name: str, subnet: str) -> None: ...

    def compose(self, app_dir: Path, args: Sequence[str], **kwargs: object) -> CommandResult: ...

    def compose_unlocked(self, app_dir: Path, args: Sequence[str], **kwargs: object) -> CommandResult: ...

    def project_running(self, app_dir: Path) -> bool: ...

    def pull_references(self, references: Sequence[str]) -> None: ...

    def write_image_lock(self, app_dir: Path) -> list[dict[str, str]]: ...


class ApplyStorage(Protocol):
    def resolve_paths(self, app_id: str, catalog: Catalog) -> tuple[dict[str, str], bool]: ...

    def prepare_paths(self, app_id: str, catalog: Catalog, paths: dict[str, str]) -> None: ...


class ApplyHooks(Protocol):
    def run(
        self,
        app_id: str,
        hook: str,
        *,
        version: str,
        app_dir: Path,
        storage_paths: dict[str, str],
        timeout: float = 1800,
        backup_tmp: Path | None = None,
        restore_source: Path | None = None,
        restore_snapshot_root: Path | None = None,
        backup_external_file: Path | None = None,
        config_override: JsonObject | None = None,
    ) -> None: ...


class ApplyHealth(Protocol):
    def wait(self, app_id: str, app_dir: Path, version: str, storage_paths: dict[str, str]) -> None: ...


class ApplyBackup(Protocol):
    def create(
        self,
        app_id: str,
        *,
        reason: str = "manual",
        retention: bool = True,
    ) -> JsonObject: ...

    def materialize(self, source: str, target: Path) -> tuple[Path, Path | None]: ...


ApplyServiceFactory = Callable[
    [JsonObject],
    tuple[ApplyStorage, ApplyHooks, ApplyHealth, ApplyBackup],
]
