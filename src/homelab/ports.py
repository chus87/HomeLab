from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from .models.operation import OperationRecord, OperationStep


class PlanStateRepository(Protocol):
    def applications(self) -> dict[str, dict[str, Any]]: ...


class OperationRepository(PlanStateRepository, Protocol):
    def application(self, app_id: str) -> dict[str, Any] | None: ...

    def begin_operation(
        self,
        command: str,
        *,
        plan: Mapping[str, Any] | None = None,
        parent_operation_id: str | None = None,
        retry_of: str | None = None,
    ) -> str: ...

    def heartbeat_operation(self, operation_id: str) -> None: ...

    def step(
        self,
        operation_id: str,
        app_id: str,
        step: str,
        status: str,
        detail: str = "",
    ) -> None: ...

    def finish_operation(
        self,
        operation_id: str,
        status: str,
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
        storage_paths: dict[str, str],
        image_lock: list[dict[str, Any]],
    ) -> None: ...

    def restore_application(self, app_id: str, snapshot: dict[str, Any] | None) -> None: ...


class OperationHistoryRepository(OperationRepository, Protocol):
    def operation(self, operation_id: str) -> OperationRecord | None: ...

    def operations(self, *, limit: int = 20, command: str | None = None) -> list[OperationRecord]: ...

    def operation_steps(self, operation_id: str) -> list[OperationStep]: ...

    def completed_operation_apps(self, operation_id: str) -> set[str]: ...

    def operation_step_detail(self, operation_id: str, app_id: str, step: str) -> str | None: ...

    def backup(self, backup_id: str) -> dict[str, Any] | None: ...

    def resumable_operation_record(self, command: str = "apply") -> OperationRecord | None: ...

    def mark_operation_rolled_back(self, operation_id: str, rollback_operation_id: str) -> None: ...


ConfigMutator = Callable[[dict[str, Any]], dict[str, Any]]


class ConfigurationRepository(Protocol):
    def load(self) -> dict[str, Any]: ...

    def save(self, data: dict[str, Any]) -> None: ...

    def update(self, mutator: ConfigMutator) -> dict[str, Any]: ...


class ContainerRuntime(Protocol):
    def info_ok(self) -> bool: ...

    def ensure_network(self, name: str, subnet: str) -> None: ...

    def compose(self, app_dir: Path, args: Sequence[str], **kwargs: Any) -> Any: ...

    def compose_unlocked(self, app_dir: Path, args: Sequence[str], **kwargs: Any) -> Any: ...

    def project_running(self, app_dir: Path) -> bool: ...

    def pull_references(self, references: Sequence[str]) -> None: ...

    def write_image_lock(self, app_dir: Path) -> list[dict[str, str]]: ...
