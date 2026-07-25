from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass

from ..models import ExecutionPlan
from ..operations.apply import ApplicationExecutor
from ..operations.history import OperationCoordinator


@dataclass(frozen=True, slots=True)
class ApplyRequest:
    plan: ExecutionPlan | None = None
    resume_operation_id: str | None = None


@dataclass(frozen=True, slots=True)
class ApplyResult:
    operation_id: str | None
    resumed: bool

    @property
    def has_pending_work(self) -> bool:
        return self.operation_id is not None


MaintenanceFactory = Callable[[int], AbstractContextManager[object]]


class ApplyUseCase:
    def __init__(
        self,
        *,
        coordinator: OperationCoordinator,
        executor_factory: Callable[[], ApplicationExecutor],
        maintenance: MaintenanceFactory,
        reload_runtime: Callable[[], None],
        post_apply: Callable[[], None],
    ) -> None:
        self.coordinator = coordinator
        self.executor_factory = executor_factory
        self.maintenance = maintenance
        self.reload_runtime = reload_runtime
        self.post_apply = post_apply

    def execute(self, request: ApplyRequest) -> ApplyResult:
        if request.resume_operation_id is not None:
            with self.maintenance(86400):
                operation_id = self.coordinator.resume(request.resume_operation_id)
            return ApplyResult(operation_id=operation_id, resumed=True)
        if request.plan is None:
            raise ValueError("ApplyRequest requiere plan o resume_operation_id")
        with self.maintenance(86400):
            operation_id = self.executor_factory().execute(request.plan)
            self.reload_runtime()
            self.post_apply()
        return ApplyResult(operation_id=operation_id, resumed=False)
