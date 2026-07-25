from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ..catalog import Catalog
from ..errors import ConflictError, RollbackError, ValidationError
from ..models import ApplicationPlan, ExecutionPlan
from ..models.operation import OperationRecord
from ..planning.planner import Planner, compute_plan_preconditions
from ..ports import ConfigurationRepository, OperationHistoryRepository
from ..storage import StorageManager
from ..versions import VersionLockStore, compare_versions
from .apply import ApplicationExecutor
from .restore import RestoreManager


class OperationCoordinator:
    """Casos de uso de historial que no dependen de la interfaz CLI."""

    def __init__(
        self,
        *,
        catalog: Catalog,
        state: OperationHistoryRepository,
        version_lock: VersionLockStore,
        config_store: ConfigurationRepository,
        config_provider: Callable[[], dict[str, Any]],
        storage_provider: Callable[[], StorageManager],
        executor_factory: Callable[[], ApplicationExecutor],
        restore_provider: Callable[[], RestoreManager],
        reload_runtime: Callable[[], None],
    ) -> None:
        self.catalog = catalog
        self.state = state
        self.version_lock = version_lock
        self.config_store = config_store
        self.config_provider = config_provider
        self.storage_provider = storage_provider
        self.executor_factory = executor_factory
        self.restore_provider = restore_provider
        self.reload_runtime = reload_runtime

    def _record(self, operation_id: str, *, resumable: bool = False) -> OperationRecord:
        if operation_id == "latest":
            record = self.state.resumable_operation_record("apply")
        else:
            record = self.state.operation(operation_id)
        if record is None:
            raise ValidationError("No se encontró la operación solicitada")
        if resumable and record.status not in {"failed", "cancelled", "partially_succeeded"}:
            raise ConflictError(f"La operación {record.operation_id} no se puede reanudar desde {record.status}")
        if not record.plan:
            raise ConflictError(
                f"La operación {record.operation_id} no contiene un plan persistido; fue creada por una versión antigua"
            )
        return record

    def resume(self, operation_id: str = "latest") -> str | None:
        record = self._record(operation_id, resumable=True)
        plan = ExecutionPlan.from_mapping(record.plan or {})
        current = compute_plan_preconditions(
            self.catalog,
            self.config_provider(),
            self.state,
            self.version_lock,
        )
        if plan.preconditions:
            compatible, changed = plan.preconditions.compatible_for_resume(current)
            if not compatible:
                raise ConflictError(
                    "No se puede reanudar porque han cambiado: " + ", ".join(changed)
                )
        remaining = plan.remaining(self.state.completed_operation_apps(record.operation_id))
        if not remaining.applications:
            return None
        current_plan = Planner(
            self.catalog,
            self.config_provider(),
            self.state,
            self.version_lock,
            self.storage_provider(),
        ).build()
        current_by_id = {item.app_id: item for item in current_plan.applications}
        changed_apps: list[str] = []
        for original in remaining.applications:
            candidate = current_by_id.get(original.app_id)
            if candidate is None or (
                candidate.target_version != original.target_version
                or candidate.input_sha256 != original.input_sha256
                or candidate.desired_checksum != original.desired_checksum
            ):
                changed_apps.append(original.app_id)
        if changed_apps:
            raise ConflictError(
                "No se puede reanudar porque cambió la intención de: " + ", ".join(changed_apps)
            )
        resumed = remaining.with_preconditions(
            current,
            plan_id=f"{plan.plan_id or 'plan'}-resume-{record.operation_id[-8:]}",
        )
        return self.executor_factory().execute(
            resumed,
            parent_operation_id=record.operation_id,
            retry_of=record.operation_id,
        )

    def _rollback_targets(self, record: OperationRecord) -> tuple[ExecutionPlan, list[ApplicationPlan]]:
        plan = ExecutionPlan.from_mapping(record.plan or {})
        completed = self.state.completed_operation_apps(record.operation_id)
        targets = [item for item in reversed(plan.applications) if item.app_id in completed]
        unsupported = [item.app_id for item in targets if item.action in {"install", "reconfigure"}]
        if unsupported:
            raise ConflictError(
                "Rollback histórico no seguro para instalaciones nuevas o reconfiguraciones: "
                + ", ".join(unsupported)
            )
        return plan, targets

    def _prepare_rollback_backups(
        self,
        record: OperationRecord,
        targets: list[ApplicationPlan],
    ) -> dict[str, dict[str, Any]]:
        prepared: dict[str, dict[str, Any]] = {}
        for item in targets:
            if item.action not in {"upgrade", "downgrade"}:
                continue
            backup_id = self.state.operation_step_detail(
                record.operation_id, item.app_id, "safety-backup"
            )
            backup = self.state.backup(backup_id) if backup_id else None
            if not backup or backup.get("status") != "succeeded":
                raise ConflictError(
                    f"{item.app_id}: falta el backup de seguridad necesario para el rollback"
                )
            if not item.current_version:
                raise ConflictError(f"{item.app_id}: el plan no conserva la versión anterior")
            prepared[item.app_id] = backup
        return prepared

    def _set_desired_version(self, app_id: str, version: str) -> None:
        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            data["apps"][app_id]["version"] = version
            return data

        self.config_store.update(mutate)
        self.reload_runtime()

    def _rollback_version(
        self,
        rollback_id: str,
        item: ApplicationPlan,
        backup: dict[str, Any],
    ) -> None:
        if item.current_version is None:
            raise RollbackError(f"{item.app_id}: el plan no conserva la versión anterior")

        previous_desired_version = str(
            self.config_provider().get("apps", {}).get(item.app_id, {}).get("version", "")
        )
        self._set_desired_version(item.app_id, item.current_version)
        installed = self.state.application(item.app_id)
        if not installed:
            raise RollbackError(f"{item.app_id}: ya no aparece como instalada")

        installed_version = str(installed["version"])
        direction = (
            "upgrade"
            if compare_versions(item.current_version, installed_version) > 0
            else "downgrade"
        )
        rollback_item = replace(
            item,
            action=direction,
            current_version=installed_version,
            target_version=item.current_version,
            warnings=("Rollback histórico solicitado",),
        )
        try:
            rollback_executor = self.executor_factory()
            rollback_executor.ensure_runtime()
            rollback_executor.apply_one(rollback_id, rollback_item)
            self.reload_runtime()
            self.restore_provider().restore(item.app_id, str(backup["path"]))
        except BaseException as primary_error:
            if not previous_desired_version:
                raise
            try:
                self._set_desired_version(item.app_id, previous_desired_version)
            except BaseException as rollback_error:
                raise RollbackError(
                    f"{item.app_id}: fallaron el rollback y la restauración de la configuración",
                    primary_error=primary_error,
                    rollback_error=rollback_error,
                ) from primary_error
            raise

    def _rollback_item(
        self,
        rollback_id: str,
        item: ApplicationPlan,
        prepared: dict[str, dict[str, Any]],
        executor: ApplicationExecutor,
    ) -> None:
        if item.action == "stop":
            executor.start(item.app_id)
            return
        if item.action == "start":
            executor.stop(item.app_id)
            return
        if item.action in {"upgrade", "downgrade"}:
            self._rollback_version(rollback_id, item, prepared[item.app_id])

    def _record_failed_rollback(
        self,
        rollback_id: str,
        completed: int,
        error: BaseException,
    ) -> None:
        self.state.finish_operation(
            rollback_id,
            "partially_succeeded" if completed else "failed",
            error_type=type(error).__name__,
            error_message=str(error),
            rollback_status="failed",
        )

    def rollback(self, operation_id: str) -> str:
        record = self._record(operation_id)
        if record.status not in {"succeeded", "partially_succeeded"}:
            raise ConflictError(
                f"La operación {record.operation_id} no admite rollback desde {record.status}"
            )
        _plan, targets = self._rollback_targets(record)
        if not targets:
            raise ConflictError("La operación no contiene cambios reversibles completados")

        prepared = self._prepare_rollback_backups(record, targets)
        executor = self.executor_factory()
        executor.ensure_runtime()
        rollback_id = self.state.begin_operation(
            "rollback",
            parent_operation_id=record.operation_id,
            retry_of=None,
        )
        completed = 0
        try:
            for item in targets:
                self.state.step(rollback_id, item.app_id, "rollback-operation", "running")
                self._rollback_item(rollback_id, item, prepared, executor)
                self.state.step(rollback_id, item.app_id, "rollback-operation", "succeeded")
                completed += 1
        except BaseException as error:
            self._record_failed_rollback(rollback_id, completed, error)
            raise

        self.state.finish_operation(rollback_id, "succeeded")
        self.state.mark_operation_rolled_back(record.operation_id, rollback_id)
        return rollback_id
