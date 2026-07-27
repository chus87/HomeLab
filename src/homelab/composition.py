from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .application import HomelabApplication
from .config_validation import validate_config
from .doctor import Doctor
from .operations.apply import ApplicationExecutor
from .operations.domains import DomainManager
from .operations.history import OperationCoordinator
from .importer import ImportComposeService
from .planning import Planner
from .prompts import default_prompt
from .self_runtime import RuntimeManager
from .systemd import SystemdInstaller
from .services import CredentialExporter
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

if TYPE_CHECKING:
    from .runtime import Runtime


def build_application(runtime: Runtime) -> HomelabApplication:
    def executor_factory() -> ApplicationExecutor:
        return ApplicationExecutor(
            runtime.context,
            runtime.config_store,
            runtime.config,
            runtime.catalog,
            runtime.state,
            runtime.version_lock,
            runtime.runner,
            runtime.docker,
            runtime.storage,
            runtime.hooks,
            runtime.health,
            runtime.backup,
            runtime.logger,
        )

    def domain_manager_factory() -> DomainManager:
        return DomainManager(
            runtime.context,
            runtime.config_store,
            runtime.config,
            runtime.catalog,
            runtime.state,
            runtime.docker,
            runtime.secrets,
            runtime.hooks,
            runtime.backup,
            runtime.logger,
            prompt=default_prompt(
                non_interactive=runtime.context.non_interactive,
                assume_yes=runtime.context.assume_yes,
            ),
        )

    def doctor_factory() -> Doctor:
        return Doctor(
            runtime.context,
            runtime.config,
            runtime.lock_data,
            runtime.catalog,
            runtime.state,
            runtime.runner,
            runtime.docker,
            runtime.storage,
        )

    def runtime_manager_factory() -> RuntimeManager:
        return RuntimeManager(runtime.context, runtime.runner)

    def systemd_factory() -> SystemdInstaller:
        return SystemdInstaller(runtime.context, runtime.config, runtime.runner)

    coordinator = OperationCoordinator(
        catalog=runtime.catalog,
        state=runtime.state,
        version_lock=runtime.version_lock,
        config_store=runtime.config_store,
        config_provider=lambda: runtime.config,
        storage_provider=lambda: runtime.storage,
        executor_factory=executor_factory,
        restore_provider=lambda: runtime.restore,
        reload_runtime=runtime.reload,
    )
    planner = Planner(runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage)

    def post_apply() -> None:
        if (
            any(
                item.get("domain") and item.get("access") != "none"
                for item in runtime.config["apps"].values()
            )
            and runtime.state.installed_application("nginx-proxy-manager")
        ):
            domain_manager_factory().apply()
        CredentialExporter(
            runtime.context.paths.credentials_file,
            runtime.context.paths.user,
            runtime.config,
            runtime.catalog,
            runtime.state,
            runtime.secrets,
        ).write()

    status = StatusUseCase(
        settings=runtime.settings,
        state=runtime.state,
        docker=runtime.docker,
        catalog=runtime.catalog,
        apps_root=runtime.context.source_root / "apps",
        validate_configuration=lambda: validate_config(runtime.config),
        runtime_status=lambda: RuntimeManager(runtime.context, runtime.runner).status(),
    )
    catalog_use_case = CatalogUseCase(runtime.catalog)
    configuration_use_case = ConfigurationUseCase(runtime.catalog)
    return HomelabApplication(
        status=status,
        doctor=DoctorUseCase(doctor_factory),
        plan=PlanUseCase(planner),
        apply=ApplyUseCase(
            coordinator=coordinator,
            executor_factory=executor_factory,
            maintenance=runtime.maintenance,
            reload_runtime=runtime.reload,
            post_apply=post_apply,
        ),
        lifecycle=LifecycleUseCase(
            catalog=runtime.catalog,
            settings_provider=lambda: runtime.settings,
            config_provider=lambda: runtime.config,
            state=runtime.state,
            executor_factory=executor_factory,
            version_selector=runtime.version_lock,
            storage=runtime.storage,
            backup=runtime.backup,
            restore=runtime.restore,
            maintenance=runtime.maintenance,
        ),
        operations=OperationsUseCase(
            state=runtime.state,
            coordinator=coordinator,
            maintenance=runtime.maintenance,
            reload_runtime=runtime.reload,
        ),
        configuration=configuration_use_case,
        configuration_session=ConfigurationSessionUseCase(
            configuration_use_case,
            settings_provider=lambda: runtime.settings,
            save_settings=runtime.config_store.save_settings,
            reload_runtime=runtime.reload,
            validate_current=lambda: validate_config(runtime.config),
        ),
        catalog=catalog_use_case,
        applications=ApplicationManagementUseCase(
            catalog_use_case,
            settings_provider=lambda: runtime.settings,
            save_settings=runtime.config_store.save_settings,
            reload_runtime=runtime.reload,
        ),
        domains=DomainsUseCase(
            manager_factory=domain_manager_factory,
            maintenance=runtime.maintenance,
            is_proxy_installed=lambda: runtime.state.installed_application("nginx-proxy-manager") is not None,
        ),
        runtime=RuntimeUseCases(runtime_manager_factory, systemd_factory),
        import_compose=ImportComposeUseCase(
            ImportComposeService(
                apps_dir=runtime.context.source_root / "apps",
                cache_dir=runtime.context.paths.cache_dir / "imports",
                runtime_apps_dir=Path(str(runtime.config["local_root"])),
            )
        ),
        executor_factory=executor_factory,
        domain_manager_factory=domain_manager_factory,
    )
