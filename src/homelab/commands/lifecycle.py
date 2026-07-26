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
    DoctorRequest,
    load_saved_plan,
)
from .common import confirm, detect_network, ensure_admin, reload_runtime
from .configuration import configure_domains


def _structured(runtime: Runtime) -> bool:
    context = runtime.context
    return bool(
        getattr(context, "output_json", False)
        or getattr(context, "output_json_lines", False)
    )


def cmd_plan(runtime: Runtime, args: argparse.Namespace) -> int:
    save_value = getattr(args, "save", None)
    save_to = Path(save_value).expanduser() if save_value else None
    use_case = runtime.application.plan
    result = use_case.execute(PlanRequest(save_to=save_to))
    data = dict(result.data)
    if result.saved_to is not None:
        if _structured(runtime):
            data["saved_to"] = str(result.saved_to)
        else:
            runtime.ui.ok(f"Plan guardado: {result.saved_to}")
    if _structured(runtime):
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
    """Compatibility helper delegated to the application composition root."""
    return runtime.application.executor_factory()


def _operation_coordinator(runtime: Runtime) -> OperationCoordinator:
    """Compatibility helper delegated to the application composition root."""
    return runtime.application.apply.coordinator


def _load_saved_plan(path: str) -> ExecutionPlan:
    target = Path(path).expanduser()
    schema_path = Path(__file__).resolve().parents[3] / "schemas" / "plan.schema.json"
    return load_saved_plan(target, schema_path)


def _domain_manager(runtime: Runtime) -> DomainManager:
    return runtime.application.domain_manager_factory()


def _lifecycle_use_case(runtime: Runtime) -> LifecycleUseCase:
    return runtime.application.lifecycle


def _post_apply(runtime: Runtime) -> None:
    runtime.application.apply.post_apply()


def _apply_use_case(runtime: Runtime) -> ApplyUseCase:
    return runtime.application.apply


def cmd_apply(runtime: Runtime, args: argparse.Namespace) -> int:
    resume = getattr(args, "resume", None)
    if resume:
        if not runtime.context.assume_yes and not confirm(
            runtime.context, "¿Reanudar la operación?", False
        ):
            raise CancelledError()
        result = _apply_use_case(runtime).execute(ApplyRequest(resume_operation_id=resume))
        if _structured(runtime):
            runtime.ui.json({"operation_id": result.operation_id, "resumed": True})
        elif result.operation_id is None:
            runtime.ui.ok("La operación no tiene aplicaciones pendientes")
        else:
            runtime.ui.ok(f"Operación reanudada correctamente: {result.operation_id}")
        return 0

    detect_network(runtime)
    ensure_admin(runtime)
    if not runtime.settings.storage.pinned:
        storage = runtime.storage.configure_automatic()
        runtime.application.configuration_session.set_storage(storage)
    saved_plan = getattr(args, "plan", None)
    plan = (
        _load_saved_plan(saved_plan)
        if saved_plan
        else runtime.application.plan.execute(PlanRequest()).plan
    )
    if not runtime.context.assume_yes and not confirm(runtime.context, "¿Aplicar el plan?", False):
        raise CancelledError()
    result = _apply_use_case(runtime).execute(ApplyRequest(plan=plan))
    if _structured(runtime):
        runtime.ui.json({"operation_id": result.operation_id, "resumed": False})
    else:
        runtime.ui.ok(f"Plan aplicado correctamente: {result.operation_id}")
    return 0


def cmd_pull(runtime: Runtime, _args: argparse.Namespace) -> int:
    selected = _lifecycle_use_case(runtime).pull()
    if _structured(runtime):
        runtime.ui.json({"pulled": list(selected)})
    return 0


def cmd_start(runtime: Runtime, _args: argparse.Namespace) -> int:
    result = _lifecycle_use_case(runtime).start()
    if _structured(runtime):
        runtime.ui.json({"started": list(result.started), "skipped_nas": list(result.skipped_nas)})
    for app_id in result.skipped_nas:
        runtime.ui.warning(f"{app_id}: no se arranca porque el NAS no está disponible")
    return 0


def cmd_stop(runtime: Runtime, _args: argparse.Namespace) -> int:
    stopped = _lifecycle_use_case(runtime).stop()
    if _structured(runtime):
        runtime.ui.json({"stopped": list(stopped)})
    return 0


def cmd_backup(runtime: Runtime, args: argparse.Namespace) -> int:
    result = _lifecycle_use_case(runtime).backup_apps(
        getattr(args, "app_id", None),
        initialize=getattr(args, "backup_init", False),
    )
    if result.initialized is not None:
        if _structured(runtime):
            runtime.ui.json(result.initialized)
        else:
            runtime.ui.ok(
                f"Repositorio Restic preparado: {result.initialized['repository']} "
                f"({result.initialized['repository_id']})"
            )
        return 0
    if _structured(runtime):
        runtime.ui.json(
            {"backups": [{"app_id": app_id, "result": backup} for app_id, backup in result.backups]}
        )
    else:
        for app_id, backup in result.backups:
            runtime.ui.ok(f"Backup de {app_id}: {backup['path']}")
    return 0


def cmd_restore(runtime: Runtime, args: argparse.Namespace) -> int:
    _lifecycle_use_case(runtime).restore(
        args.app_id,
        args.source,
        verify_only=args.verify_only,
    )
    if _structured(runtime):
        runtime.ui.json(
            {"app_id": args.app_id, "source": args.source, "verified_only": args.verify_only}
        )
    else:
        runtime.ui.ok("Backup verificado" if args.verify_only else "Restauración completada")
    return 0


def cmd_status(runtime: Runtime, args: argparse.Namespace) -> int:
    result = runtime.application.status.execute(operation_limit=getattr(args, "limit", 5))
    data = {
        "configuration_valid": result.configuration_valid,
        "docker_available": result.docker_available,
        "nas": {"available": result.nas_available, "detail": result.nas_detail},
        "runtime": result.runtime,
        "applications": [
            {
                "app_id": item.app_id,
                "version": item.version,
                "enabled": item.enabled,
                "state": item.state.value,
                "health": item.health,
                "update_available": item.update_available,
                "target_version": item.target_version,
                "last_backup": item.last_backup,
            }
            for item in result.applications
        ],
        "recent_operations": [
            {
                "operation_id": item.operation_id,
                "command": item.command,
                "status": item.status,
                "started_at": item.started_at,
                "current_app": item.current_app,
                "current_step": item.current_step,
            }
            for item in result.recent_operations
        ],
        "last_backup": result.last_backup,
        "overdue_backups": list(result.overdue_backups),
        "interrupted_operations": list(result.interrupted_operations),
    }
    if runtime.context.output_json or runtime.context.output_json_lines:
        runtime.ui.json(data)
        for warning in result.warnings:
            runtime.ui.warning(warning)
    else:
        runtime.ui.header("ESTADO GENERAL")
        runtime.ui.table(
            ["Componente", "Estado", "Detalle"],
            [
                ("Configuración", "válida" if result.configuration_valid else "error", "homelab config validate"),
                ("Docker", "disponible" if result.docker_available else "no disponible", ""),
                ("NAS", "disponible" if result.nas_available else "no disponible", result.nas_detail),
                ("Runtime", result.runtime.get("current", "no disponible"), result.runtime.get("previous", "")),
                ("Último backup", result.last_backup or "no disponible", ", ".join(result.overdue_backups) or "sin atrasos"),
            ],
        )
        runtime.ui.table(
            ["Aplicación", "Versión", "Estado", "Salud", "Actualización"],
            [
                (
                    item.app_id,
                    item.version,
                    item.state.value,
                    item.health,
                    item.target_version if item.update_available else "—",
                )
                for item in result.applications
            ],
        )
        if result.recent_operations:
            runtime.ui.table(
                ["Operación", "Comando", "Estado", "Inicio", "Paso"],
                [
                    (item.operation_id, item.command, item.status, item.started_at, item.current_step or "—")
                    for item in result.recent_operations
                ],
            )
        for warning in result.warnings:
            runtime.ui.warning(warning)
    if not result.configuration_valid:
        return 3
    if not result.ok:
        return 2
    return 0


def cmd_doctor(runtime: Runtime, args: argparse.Namespace) -> int:
    result = runtime.application.doctor.execute(DoctorRequest(preflight=args.mode == "preflight"))
    code = result.exit_code
    findings = result.findings
    if _structured(runtime):
        runtime.ui.json(
            {
                "exit_code": code,
                "findings": [
                    {"level": item.level, "name": item.name, "detail": item.detail}
                    for item in findings
                ],
            }
        )
    else:
        for finding in findings:
            if finding.level == "ok":
                runtime.ui.ok(f"{finding.name}{': ' + finding.detail if finding.detail else ''}")
            elif finding.level == "warning":
                runtime.ui.warning(f"{finding.name}: {finding.detail}")
            else:
                runtime.ui.error(f"{finding.name}: {finding.detail}")
        runtime.ui.print(
            f"\nResumen: {sum(x.level == 'error' for x in findings)} errores, "
            f"{sum(x.level == 'warning' for x in findings)} avisos"
        )
    return code


def cmd_domains(runtime: Runtime, args: argparse.Namespace) -> int:
    if args.configure or not runtime.context.non_interactive:
        configure_domains(runtime)
    applied = runtime.application.domains.execute().applied
    if _structured(runtime):
        runtime.ui.json({"applied": applied})
    return 0


def cmd_timers(runtime: Runtime, _args: argparse.Namespace) -> int:
    result = runtime.application.runtime.install_timers()
    installed_path = result.installed_path
    if _structured(runtime):
        runtime.ui.json({"installed_path": str(installed_path) if installed_path else None})
    else:
        runtime.ui.ok("Servicios y temporizadores instalados")
    return 0


def cmd_self(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.self_action or "status"
    try:
        result = runtime.application.runtime.execute(action, keep=args.keep)
        status = result.status
        path = result.installed_path
    except ValueError as exc:
        raise ValidationError(f"Subcomando self desconocido: {action}") from exc

    if _structured(runtime):
        runtime.ui.json(
            {
                "action": action,
                "status": status,
                "installed_path": str(path) if path else None,
            }
        )
    elif action == "status" and status is not None:
        runtime.ui.table(["Elemento", "Ruta"], status.items())
    elif action in {"install", "update"}:
        runtime.ui.ok(f"Runtime instalado: {path}")
    elif action == "rollback":
        runtime.ui.ok("Runtime anterior activado")
    elif action == "verify":
        runtime.ui.ok("Runtime válido")
    return 0


def _operations_use_case(runtime: Runtime) -> OperationsUseCase:
    return runtime.application.operations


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
    if _structured(runtime):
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
    if _structured(runtime):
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
