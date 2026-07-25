from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Literal

from ..errors import ValidationError
from ..models import OperationRecord, OperationStep
from ..operations.history import OperationCoordinator
from ..ports import OperationHistoryRepository

OperationAction = Literal["list", "show", "resume", "rollback"]


@dataclass(frozen=True, slots=True)
class OperationsRequest:
    action: OperationAction
    operation_id: str = "latest"
    limit: int = 20
    command: str | None = None


@dataclass(frozen=True, slots=True)
class OperationsResult:
    records: tuple[OperationRecord, ...] = ()
    record: OperationRecord | None = None
    steps: tuple[OperationStep, ...] = ()
    created_operation_id: str | None = None


MaintenanceFactory = Callable[[int], AbstractContextManager[object]]


class OperationsUseCase:
    def __init__(
        self,
        *,
        state: OperationHistoryRepository,
        coordinator: OperationCoordinator,
        maintenance: MaintenanceFactory,
        reload_runtime: Callable[[], None],
    ) -> None:
        self.state = state
        self.coordinator = coordinator
        self.maintenance = maintenance
        self.reload_runtime = reload_runtime

    def execute(self, request: OperationsRequest) -> OperationsResult:
        if request.action == "list":
            records = self.state.operations(limit=request.limit, command=request.command)
            return OperationsResult(records=tuple(records))
        if request.action == "show":
            record = self.state.operation(request.operation_id)
            if record is None:
                raise ValidationError(f"Operación desconocida: {request.operation_id}")
            return OperationsResult(
                record=record,
                steps=tuple(self.state.operation_steps(record.operation_id)),
            )
        if request.action == "resume":
            with self.maintenance(86400):
                operation_id = self.coordinator.resume(request.operation_id)
            return OperationsResult(created_operation_id=operation_id)
        if request.action == "rollback":
            with self.maintenance(86400):
                operation_id = self.coordinator.rollback(request.operation_id)
            self.reload_runtime()
            return OperationsResult(created_operation_id=operation_id)
        raise ValidationError(f"Acción de operaciones desconocida: {request.action}")
