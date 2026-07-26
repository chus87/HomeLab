from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from ..application import HomelabApplication
from ..types import JsonValue
from ..use_cases import ApplyRequest, DoctorRequest, OperationsRequest, PlanRequest
from .prompts import ConfirmationRequest
from .screens import SCREENS, SCREEN_BY_ID
from .state import TuiState

T = TypeVar("T")


class TuiController:
    """Headless controller shared by Textual and tests; no subprocess or CLI handlers."""

    screens = tuple(screen.id for screen in SCREENS)

    def __init__(self, application: HomelabApplication) -> None:
        self.application = application
        self.state = TuiState()

    def navigate(self, screen: str) -> None:
        if screen not in SCREEN_BY_ID:
            raise ValueError(f"Pantalla desconocida: {screen}")
        self.state.current_screen = screen
        self.state.history.append(screen)
        self.state.message = SCREEN_BY_ID[screen].description

    def cancel(self) -> None:
        self.state.cancelled = True
        self.state.message = "Operación cancelada"

    def _run(self, label: str, action: Callable[[], T]) -> T:
        if self.state.busy:
            raise RuntimeError("Ya hay una operación en curso")
        self.state.busy = True
        self.state.cancelled = False
        self.state.progress.append(label)
        try:
            result = action()
            self.state.message = f"Completado: {label}"
            return result
        except Exception as exc:
            self.state.message = f"Error en {label}: {exc}"
            raise
        finally:
            self.state.busy = False

    def load_status(self):
        return self._run("estado", self.application.status.execute)

    def run_doctor(self, *, preflight: bool = False):
        return self._run(
            "diagnóstico",
            lambda: self.application.doctor.execute(DoctorRequest(preflight=preflight)),
        )

    def set_applications(self, app_ids: tuple[str, ...], *, selected: bool):
        return self._run(
            "selección de aplicaciones",
            lambda: self.application.applications.set_selected(app_ids, selected=selected),
        )

    def set_feature(self, app_id: str, feature: str, *, enabled: bool):
        return self._run(
            "función opcional",
            lambda: self.application.applications.set_feature(
                app_id,
                feature,
                enabled=enabled,
            ),
        )

    def set_version(self, app_id: str, version: str):
        return self._run(
            "versión",
            lambda: self.application.applications.set_version(app_id, version),
        )

    def create_plan(self):
        return self._run("plan", lambda: self.application.plan.execute(PlanRequest()))

    def apply_plan(self, plan, *, confirmed: bool = True):
        ConfirmationRequest("Aplicar el plan", destructive=True).require(confirmed)
        return self._run(
            "aplicación del plan",
            lambda: self.application.apply.execute(ApplyRequest(plan=plan)),
        )

    def list_operations(self, *, limit: int = 20):
        return self._run(
            "historial de operaciones",
            lambda: self.application.operations.execute(OperationsRequest("list", limit=limit)),
        )

    def resume(self, operation_id: str = "latest", *, confirmed: bool = True):
        ConfirmationRequest("Reanudar la operación").require(confirmed)
        return self._run(
            "reanudación",
            lambda: self.application.operations.execute(
                OperationsRequest("resume", operation_id=operation_id)
            ),
        )

    def rollback(self, operation_id: str, *, confirmed: bool = True):
        ConfirmationRequest("Ejecutar rollback", destructive=True).require(confirmed)
        return self._run(
            "rollback",
            lambda: self.application.operations.execute(
                OperationsRequest("rollback", operation_id=operation_id)
            ),
        )

    def create_backup(self, app_id: str | None = None):
        return self._run("backup", lambda: self.application.lifecycle.backup_apps(app_id))

    def verify_backup(self, app_id: str, source: str):
        return self._run(
            "verificación de backup",
            lambda: self.application.lifecycle.restore(app_id, source, verify_only=True),
        )

    def restore_backup(
        self,
        app_id: str,
        source: str,
        *,
        confirmed: bool = True,
    ) -> None:
        ConfirmationRequest("Restaurar el backup", destructive=True).require(confirmed)
        self._run(
            "restauración",
            lambda: self.application.lifecycle.restore(app_id, source, verify_only=False),
        )

    def apply_domains(self, *, confirmed: bool = True):
        ConfirmationRequest("Aplicar dominios").require(confirmed)
        return self._run("dominios", self.application.domains.execute)

    def runtime_action(self, action: str, *, keep: int = 3, confirmed: bool = True):
        if action in {"install", "update", "rollback", "prune"}:
            ConfirmationRequest(f"Runtime: {action}", destructive=True).require(confirmed)
        return self._run(
            f"runtime {action}",
            lambda: self.application.runtime.execute(action, keep=keep),
        )

    def current_configuration(self):
        return self.application.configuration_session.current()

    def validate_configuration(self) -> bool:
        return self.application.configuration_session.validate()

    def set_configuration(
        self,
        path: tuple[str, ...],
        value: JsonValue,
        *,
        dry_run: bool = False,
    ):
        return self._run(
            "configuración",
            lambda: self.application.configuration_session.set_path(
                path,
                value,
                dry_run=dry_run,
            ),
        )
