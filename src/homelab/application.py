from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .operations.apply import ApplicationExecutor
from .operations.domains import DomainManager
from .use_cases import (
    ApplyUseCase,
    ApplicationManagementUseCase,
    CatalogUseCase,
    ConfigurationSessionUseCase,
    ConfigurationUseCase,
    DoctorUseCase,
    DomainsUseCase,
    LifecycleUseCase,
    ImportComposeUseCase,
    OperationsUseCase,
    PlanUseCase,
    StatusUseCase,
    RuntimeUseCases,
)


@dataclass(frozen=True, slots=True)
class HomelabApplication:
    """Fachada tipada compartida por CLI, asistente, menú y TUI."""

    status: StatusUseCase
    doctor: DoctorUseCase
    plan: PlanUseCase
    apply: ApplyUseCase
    lifecycle: LifecycleUseCase
    operations: OperationsUseCase
    configuration: ConfigurationUseCase
    configuration_session: ConfigurationSessionUseCase
    catalog: CatalogUseCase
    applications: ApplicationManagementUseCase
    domains: DomainsUseCase
    runtime: RuntimeUseCases
    import_compose: ImportComposeUseCase
    executor_factory: Callable[[], ApplicationExecutor]
    domain_manager_factory: Callable[[], DomainManager]
