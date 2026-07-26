from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from ..models import HomelabSettings, InstalledApplication, OperationRecord


class ServiceState(StrEnum):
    RUNNING = "running"
    STOPPED = "stopped"
    ERROR = "error"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ApplicationStatus:
    app_id: str
    version: str
    enabled: bool
    state: ServiceState
    health: str
    update_available: bool
    target_version: str
    last_backup: str | None


@dataclass(frozen=True, slots=True)
class OperationStatus:
    operation_id: str
    command: str
    status: str
    started_at: str
    current_app: str | None
    current_step: str | None


@dataclass(frozen=True, slots=True)
class StatusResult:
    configuration_valid: bool
    docker_available: bool
    nas_available: bool
    nas_detail: str
    runtime: dict[str, str]
    applications: tuple[ApplicationStatus, ...]
    recent_operations: tuple[OperationStatus, ...]
    last_backup: str | None
    overdue_backups: tuple[str, ...]
    interrupted_operations: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.configuration_valid and all(
            app.state not in {ServiceState.ERROR} for app in self.applications
        )


class StatusState(Protocol):
    def installed_applications(self) -> tuple[InstalledApplication, ...]: ...

    def operations(self, *, limit: int = 20, command: str | None = None) -> list[OperationRecord]: ...

    def nas_record(self): ...


class StatusDocker(Protocol):
    def info_ok(self) -> bool: ...

    def project_running(self, app_dir: Path) -> bool: ...

    def container_state_models(self, app_dir: Path) -> Sequence[object]: ...


class StatusCatalog(Protocol):
    def get(self, app_id: str): ...


class StatusUseCase:
    def __init__(
        self,
        *,
        settings: HomelabSettings,
        state: StatusState,
        docker: StatusDocker,
        catalog: StatusCatalog,
        apps_root: Path,
        validate_configuration: Callable[[], None],
        runtime_status: Callable[[], dict[str, str]],
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.state = state
        self.docker = docker
        self.catalog = catalog
        self.apps_root = apps_root
        self.validate_configuration = validate_configuration
        self.runtime_status = runtime_status
        self.now = now or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def _parse_time(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    def _configuration(self, warnings: list[str]) -> bool:
        try:
            self.validate_configuration()
        except (ValueError, OSError) as exc:
            warnings.append(f"Configuración no válida: {exc}")
            return False
        return True

    def _docker(self, warnings: list[str]) -> bool:
        try:
            return self.docker.info_ok()
        except (OSError, RuntimeError) as exc:
            warnings.append(f"No se pudo consultar Docker: {exc}")
            return False

    def _runtime(self, warnings: list[str]) -> dict[str, str]:
        try:
            return self.runtime_status()
        except (OSError, RuntimeError) as exc:
            warnings.append(f"No se pudo consultar el runtime permanente: {exc}")
            return {"current": "no disponible", "previous": "no disponible", "binary": "no disponible"}

    def _application(
        self,
        installed: InstalledApplication,
        *,
        docker_available: bool,
        warnings: list[str],
    ) -> ApplicationStatus:
        state = ServiceState.UNKNOWN
        health = "unknown"
        if docker_available:
            app_dir = self.apps_root / installed.app_id
            try:
                running = self.docker.project_running(app_dir)
                state = ServiceState.RUNNING if running else ServiceState.STOPPED
                if running:
                    containers = self.docker.container_state_models(app_dir)
                    health_values = [str(getattr(item, "health", "")) for item in containers]
                    if any(value == "unhealthy" for value in health_values):
                        state = ServiceState.ERROR
                        health = "unhealthy"
                    elif health_values and all(value in {"healthy", ""} for value in health_values):
                        health = "healthy"
            except (OSError, RuntimeError, ValueError) as exc:
                warnings.append(f"{installed.app_id}: no se pudo consultar el estado: {exc}")
                state = ServiceState.ERROR
                health = "error"
        try:
            recommended = str(self.catalog.get(installed.app_id).versions.recommended)
        except (KeyError, ValueError):
            recommended = installed.version
        return ApplicationStatus(
            app_id=installed.app_id,
            version=installed.version,
            enabled=installed.enabled,
            state=state,
            health=health,
            update_available=bool(recommended and recommended != installed.version),
            target_version=recommended,
            last_backup=installed.last_backup,
        )

    def execute(self, *, operation_limit: int = 5) -> StatusResult:
        warnings: list[str] = []
        configuration_valid = self._configuration(warnings)
        docker_available = self._docker(warnings)
        try:
            nas = self.state.nas_record()
            nas_available = bool(nas.available)
            nas_detail = f"última comprobación: {nas.checked_at or 'desconocida'}"
        except (OSError, RuntimeError, ValueError) as exc:
            nas_available = False
            nas_detail = "sin estado persistido"
            warnings.append(f"No se pudo consultar el NAS: {exc}")

        installed = self.state.installed_applications()
        applications = tuple(
            self._application(item, docker_available=docker_available, warnings=warnings)
            for item in installed
        )
        records = self.state.operations(limit=max(1, min(operation_limit, 50)))
        recent = tuple(
            OperationStatus(
                record.operation_id,
                record.command,
                record.status,
                record.started_at,
                record.current_app,
                record.current_step,
            )
            for record in records
        )
        interrupted = tuple(
            record.operation_id
            for record in records
            if record.status in {"failed", "cancelled", "partially_succeeded", "running"}
        )
        backups = [(item.app_id, self._parse_time(item.last_backup), item.last_backup) for item in installed]
        dated = [(app_id, stamp, raw) for app_id, stamp, raw in backups if stamp is not None]
        latest = max(dated, key=lambda item: item[1])[2] if dated else None
        cutoff_seconds = 7 * 24 * 3600
        now = self.now()
        overdue = tuple(
            app_id
            for app_id, stamp, _raw in backups
            if stamp is None or (now - stamp).total_seconds() > cutoff_seconds
        )
        return StatusResult(
            configuration_valid=configuration_valid,
            docker_available=docker_available,
            nas_available=nas_available,
            nas_detail=nas_detail,
            runtime=self._runtime(warnings),
            applications=applications,
            recent_operations=recent,
            last_backup=latest,
            overdue_backups=overdue,
            interrupted_operations=interrupted,
            warnings=tuple(warnings),
        )
