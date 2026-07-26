from __future__ import annotations

import argparse
from pathlib import Path


from ..doctor import Doctor
from ..errors import CancelledError, ValidationError
from ..integrations import DuckDnsClient
from ..models import ExecutionPlan
from ..operations.apply import ApplicationExecutor
from ..operations.domains import DomainManager
from ..operations.history import OperationCoordinator
from ..operations.nas_watch import NasWatcher
from ..planning import Planner
from ..runtime import Runtime
from ..self_runtime import RuntimeManager
from ..services import CredentialExporter
from ..systemd import SystemdInstaller
from ..use_cases import (
    ApplyRequest,
    ApplyUseCase,
    ConfigurationUseCase,
    LifecycleUseCase,
    OperationsRequest,
    OperationsUseCase,
    PlanRequest,
    PlanUseCase,
    load_saved_plan,
)
from .common import confirm, detect_network, ensure_admin, reload_runtime
from .configuration import configure_domains


def cmd_plan(runtime: Runtime, args: argparse.Namespace) -> int:
    planner = Planner(
        runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage
    )
    save_value = getattr(args, "save", None)
    save_to = Path(save_value).expanduser() if save_value else None
    result = PlanUseCase(planner).execute(PlanRequest(save_to=save_to))
    data = dict(result.data)
    if result.saved_to is not None:
        if runtime.context.output_json:
            data["saved_to"] = str(result.saved_to)
        else:
            runtime.ui.ok(f"Plan guardado: {result.saved_to}")
    if runtime.context.output_json:
        runtime.ui.json(data)
    else:
        rows = []
        for item in result.plan.applications:
            paths = ", ".join(
                f"{storage.resource_id}:{storage.backend}" for storage in item.storage
            ) or "—"
            rows.append(
                (
                    item.app_id,
                    item.action,
                    item.current_version or "—",
                    item.target_version,
                    paths,
                    item.domain.domain if item.domain else "—",
                )
            )
        runtime.ui.table(
            ["Aplicación", "Acción", "Actual", "Objetivo", "Almacenamiento", "Dominio"],
            rows,
        )
        runtime.ui.print(f"Plan: {result.plan.plan_id}")
        for item in result.plan.applications:
            for warning in item.warnings:
                runtime.ui.warning(f"{item.app_id}: {warning}")
    return 0


def build_executor(runtime: Runtime) -> ApplicationExecutor:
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


def _operation_coordinator(runtime: Runtime) -> OperationCoordinator:
    return OperationCoordinator(
        catalog=runtime.catalog,
        state=runtime.state,
        version_lock=runtime.version_lock,
        config_store=runtime.config_store,
        config_provider=lambda: runtime.config,
        storage_provider=lambda: runtime.storage,
        executor_factory=lambda: build_executor(runtime),
        restore_provider=lambda: runtime.restore,
        reload_runtime=lambda: reload_runtime(runtime),
    )


def _load_saved_plan(path: str) -> ExecutionPlan:
    target = Path(path).expanduser()
    schema_path = Path(__file__).resolve().parents[3] / "schemas" / "plan.schema.json"
    return load_saved_plan(target, schema_path)


def _domain_manager(runtime: Runtime) -> DomainManager:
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
    )


def _lifecycle_use_case(runtime: Runtime) -> LifecycleUseCase:
    return LifecycleUseCase(
        catalog=runtime.catalog,
        settings_provider=lambda: runtime.settings,
        config_provider=lambda: runtime.config,
        state=runtime.state,
        executor_factory=lambda: build_executor(runtime),
        version_selector=runtime.version_lock,
        storage=runtime.storage,
        backup=runtime.backup,
        restore=runtime.restore,
        maintenance=runtime.maintenance,
    )


def _post_apply(runtime: Runtime) -> None:
    if (
        any(
            item.get("domain") and item.get("access") != "none"
            for item in runtime.config["apps"].values()
        )
        and runtime.state.installed_application("nginx-proxy-manager")
    ):
        _domain_manager(runtime).apply()
    CredentialExporter(
        runtime.context.paths.credentials_file,
        runtime.context.paths.user,
        runtime.config,
        runtime.catalog,
        runtime.state,
        runtime.secrets,
    ).write()


def _apply_use_case(runtime: Runtime) -> ApplyUseCase:
    return ApplyUseCase(
        coordinator=_operation_coordinator(runtime),
        executor_factory=lambda: build_executor(runtime),
        maintenance=runtime.maintenance,
        reload_runtime=lambda: reload_runtime(runtime),
        post_apply=lambda: _post_apply(runtime),
    )


def cmd_apply(runtime: Runtime, args: argparse.Namespace) -> int:
    resume = getattr(args, "resume", None)
    if resume:
        if not runtime.context.assume_yes and not confirm(
            runtime.context, "¿Reanudar la operación?", False
        ):
            raise CancelledError()
        result = _apply_use_case(runtime).execute(ApplyRequest(resume_operation_id=resume))
        if result.operation_id is None:
            runtime.ui.ok("La operación no tiene aplicaciones pendientes")
        else:
            runtime.ui.ok(f"Operación reanudada correctamente: {result.operation_id}")
        return 0

    detect_network(runtime)
    ensure_admin(runtime)
    if not runtime.settings.storage.pinned:
        storage = runtime.storage.configure_automatic()
        use_case = ConfigurationUseCase(runtime.catalog)
        runtime.config_store.update_settings(
            lambda settings: use_case.set_storage(settings, storage)
        )
        reload_runtime(runtime)
    saved_plan = getattr(args, "plan", None)
    planner = Planner(
        runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage
    )
    plan = _load_saved_plan(saved_plan) if saved_plan else planner.build()
    if not runtime.context.assume_yes and not confirm(runtime.context, "¿Aplicar el plan?", False):
        raise CancelledError()
    result = _apply_use_case(runtime).execute(ApplyRequest(plan=plan))
    runtime.ui.ok(f"Plan aplicado correctamente: {result.operation_id}")
    return 0


def cmd_pull(runtime: Runtime, _args: argparse.Namespace) -> int:
    _lifecycle_use_case(runtime).pull()
    return 0


def cmd_start(runtime: Runtime, _args: argparse.Namespace) -> int:
    result = _lifecycle_use_case(runtime).start()
    for app_id in result.skipped_nas:
        runtime.ui.warning(f"{app_id}: no se arranca porque el NAS no está disponible")
    return 0


def cmd_stop(runtime: Runtime, _args: argparse.Namespace) -> int:
    _lifecycle_use_case(runtime).stop()
    return 0


def cmd_backup(runtime: Runtime, args: argparse.Namespace) -> int:
    result = _lifecycle_use_case(runtime).backup_apps(
        getattr(args, "app_id", None),
        initialize=getattr(args, "backup_init", False),
    )
    if result.initialized is not None:
        if runtime.context.output_json:
            runtime.ui.json(result.initialized)
        else:
            runtime.ui.ok(
                f"Repositorio Restic preparado: {result.initialized['repository']} "
                f"({result.initialized['repository_id']})"
            )
        return 0
    for app_id, backup in result.backups:
        runtime.ui.ok(f"Backup de {app_id}: {backup['path']}")
    return 0


def cmd_restore(runtime: Runtime, args: argparse.Namespace) -> int:
    _lifecycle_use_case(runtime).restore(
        args.app_id,
        args.source,
        verify_only=args.verify_only,
    )
    runtime.ui.ok("Backup verificado" if args.verify_only else "Restauración completada")
    return 0


def cmd_doctor(runtime: Runtime, args: argparse.Namespace) -> int:
    doctor = Doctor(runtime.context, runtime.config, runtime.lock_data, runtime.catalog, runtime.state, runtime.runner, runtime.docker, runtime.storage)
    code, findings = doctor.run(preflight=args.mode == "preflight")
    if runtime.context.output_json:
        runtime.ui.json({"exit_code": code, "findings": [{"level": finding.level, "name": finding.name, "detail": finding.detail} for finding in findings]})
    else:
        for finding in findings:
            if finding.level == "ok":
                runtime.ui.ok(f"{finding.name}{': ' + finding.detail if finding.detail else ''}")
            elif finding.level == "warning":
                runtime.ui.warning(f"{finding.name}: {finding.detail}")
            else:
                runtime.ui.error(f"{finding.name}: {finding.detail}")
        runtime.ui.print(f"\nResumen: {sum(x.level == 'error' for x in findings)} errores, {sum(x.level == 'warning' for x in findings)} avisos")
    return code


def cmd_domains(runtime: Runtime, args: argparse.Namespace) -> int:
    if args.configure or not runtime.context.non_interactive:
        configure_domains(runtime)
    if runtime.state.installed_application("nginx-proxy-manager"):
        with runtime.maintenance(3600):
            _domain_manager(runtime).apply()
    return 0


def cmd_timers(runtime: Runtime, _args: argparse.Namespace) -> int:
    RuntimeManager(runtime.context, runtime.runner).install()
    SystemdInstaller(runtime.context, runtime.config, runtime.runner).install_all()
    runtime.ui.ok("Servicios y temporizadores instalados")
    return 0


def cmd_self(runtime: Runtime, args: argparse.Namespace) -> int:
    manager = RuntimeManager(runtime.context, runtime.runner)
    action = args.self_action or "status"
    if action in {"install", "update"}:
        path = manager.install()
        runtime.ui.ok(f"Runtime instalado: {path}")
    elif action == "status":
        runtime.ui.json(manager.status()) if runtime.context.output_json else runtime.ui.table(["Elemento", "Ruta"], manager.status().items())
    elif action == "rollback":
        manager.rollback()
        runtime.ui.ok("Runtime anterior activado")
    elif action == "verify":
        manager.verify()
        runtime.ui.ok("Runtime válido")
    elif action == "prune":
        manager.prune(args.keep)
    else:
        raise ValidationError(f"Subcomando self desconocido: {action}")
    return 0


def _operations_use_case(runtime: Runtime) -> OperationsUseCase:
    return OperationsUseCase(
        state=runtime.state,
        coordinator=_operation_coordinator(runtime),
        maintenance=runtime.maintenance,
        reload_runtime=lambda: reload_runtime(runtime),
    )


def _confirm_operations_action(runtime: Runtime, action: str) -> None:
    if action not in {"resume", "rollback"} or runtime.context.assume_yes:
        return
    prompt_text = (
        "¿Reanudar la operación?"
        if action == "resume"
        else "¿Ejecutar el rollback histórico? Se restaurarán versiones y datos anteriores"
    )
    if not confirm(runtime.context, prompt_text, False):
        raise CancelledError()


def _present_operations_list(runtime: Runtime, result) -> None:
    if runtime.context.output_json:
        runtime.ui.json([record.as_dict() for record in result.records])
        return
    runtime.ui.table(
        ["ID", "Comando", "Estado", "Inicio", "Aplicación", "Paso"],
        [
            (
                record.operation_id,
                record.command,
                record.status,
                record.started_at,
                record.current_app or "—",
                record.current_step or "—",
            )
            for record in result.records
        ],
    )


def _present_operation_detail(runtime: Runtime, result) -> None:
    assert result.record is not None
    if runtime.context.output_json:
        runtime.ui.json(
            {
                "operation": result.record.as_dict(),
                "steps": [step.as_dict() for step in result.steps],
            }
        )
        return
    runtime.ui.table(
        ["Campo", "Valor"],
        [
            (key, value if value is not None else "—")
            for key, value in result.record.as_dict().items()
            if key not in {"plan", "preconditions"}
        ],
    )
    runtime.ui.table(
        ["Aplicación", "Paso", "Estado", "Detalle"],
        [
            (step.app_id or "—", step.step, step.status, step.detail or "—")
            for step in result.steps
        ],
    )


def _present_operation_resume(runtime: Runtime, result) -> None:
    runtime.ui.ok(
        "No quedan aplicaciones pendientes"
        if result.created_operation_id is None
        else f"Reanudada como {result.created_operation_id}"
    )


def _present_operation_rollback(runtime: Runtime, result) -> None:
    runtime.ui.ok(f"Rollback completado: {result.created_operation_id}")


def cmd_operations(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.operations_action or "list"
    _confirm_operations_action(runtime, action)
    presenters = {
        "list": _present_operations_list,
        "show": _present_operation_detail,
        "resume": _present_operation_resume,
        "rollback": _present_operation_rollback,
    }
    try:
        presenter = presenters[action]
    except KeyError as exc:
        raise ValidationError(f"Subcomando operations desconocido: {action}") from exc
    request = OperationsRequest(
        action=action,
        operation_id=getattr(args, "operation_id", "latest"),
        limit=getattr(args, "limit", 20),
        command=getattr(args, "operation_command", None),
    )
    result = _operations_use_case(runtime).execute(request)
    presenter(runtime, result)
    return 0


def cmd_internal(runtime: Runtime, args: argparse.Namespace) -> int:
    if args.internal_action == "nas-watch":
        NasWatcher(runtime.context, runtime.config, runtime.catalog, runtime.state, runtime.docker, runtime.storage, runtime.health, runtime.logger).check()
        return 0
    if args.internal_action == "duckdns-update":
        base = runtime.config["duckdns"].get("base_domain", "")
        if not base:
            return 0
        DuckDnsClient(Path("/etc/homelab/secrets/duckdns-token"), runtime.logger).update(base)
        return 0
    raise ValidationError("Comando interno desconocido")
