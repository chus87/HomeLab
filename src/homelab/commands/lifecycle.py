from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import jsonschema

from ..config import atomic_write_json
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
from .common import confirm, detect_network, ensure_admin, reload_runtime, selected_ids
from .configuration import configure_domains


def cmd_plan(runtime: Runtime, args: argparse.Namespace) -> int:
    planner = Planner(runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage)
    plan = planner.build()
    data = planner.as_dict(plan)
    save_path = getattr(args, "save", None)
    if save_path:
        target = Path(save_path).expanduser()
        atomic_write_json(target, data)
        if runtime.context.output_json:
            data["saved_to"] = str(target)
        else:
            runtime.ui.ok(f"Plan guardado: {target}")
    if runtime.context.output_json:
        runtime.ui.json(data)
    else:
        rows = []
        for item in plan.applications:
            paths = ", ".join(f"{storage.resource_id}:{storage.backend}" for storage in item.storage) or "—"
            rows.append((item.app_id, item.action, item.current_version or "—", item.target_version, paths, item.domain.domain if item.domain else "—"))
        runtime.ui.table(["Aplicación", "Acción", "Actual", "Objetivo", "Almacenamiento", "Dominio"], rows)
        runtime.ui.print(f"Plan: {plan.plan_id}")
        for item in plan.applications:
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
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"No se puede leer el plan {target}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValidationError("El plan guardado debe contener un objeto JSON")
    schema_path = Path(__file__).resolve().parents[3] / "schemas" / "plan.schema.json"
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator(schema).validate(raw)
    except jsonschema.ValidationError as exc:
        raise ValidationError(f"Plan guardado inválido: {exc.message}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"No se puede validar el plan guardado: {exc}") from exc
    plan = ExecutionPlan.from_mapping(raw)
    if not plan.applications or plan.preconditions is None:
        raise ValidationError("El plan guardado no contiene aplicaciones o precondiciones")
    return plan


def cmd_apply(runtime: Runtime, args: argparse.Namespace) -> int:
    resume = getattr(args, "resume", None)
    if resume:
        if not runtime.context.assume_yes and not confirm(runtime.context, "¿Reanudar la operación?", False):
            raise CancelledError()
        with runtime.maintenance(86400):
            operation_id = _operation_coordinator(runtime).resume(resume)
        if operation_id is None:
            runtime.ui.ok("La operación no tiene aplicaciones pendientes")
        else:
            runtime.ui.ok(f"Operación reanudada correctamente: {operation_id}")
        return 0

    detect_network(runtime)
    ensure_admin(runtime)
    if not runtime.config["storage"].get("pinned"):
        storage = runtime.storage.configure_automatic()

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            data["storage"] = storage
            return data

        runtime.config_store.update(mutate)
        reload_runtime(runtime)
    saved_plan = getattr(args, "plan", None)
    planner = Planner(runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage)
    plan = _load_saved_plan(saved_plan) if saved_plan else planner.build()
    if not runtime.context.assume_yes and not confirm(runtime.context, "¿Aplicar el plan?", False):
        raise CancelledError()
    with runtime.maintenance(86400):
        executor = build_executor(runtime)
        operation_id = executor.execute(plan)
        reload_runtime(runtime)
        if any(item.get("domain") and item.get("access") != "none" for item in runtime.config["apps"].values()) and runtime.state.application("nginx-proxy-manager"):
            manager = DomainManager(runtime.context, runtime.config_store, runtime.config, runtime.catalog, runtime.state, runtime.docker, runtime.secrets, runtime.hooks, runtime.backup, runtime.logger)
            manager.apply()
        CredentialExporter(runtime.context.paths.credentials_file, runtime.context.paths.user, runtime.config, runtime.catalog, runtime.state, runtime.secrets).write()
    runtime.ui.ok(f"Plan aplicado correctamente: {operation_id}")
    return 0


def cmd_pull(runtime: Runtime, _args: argparse.Namespace) -> int:
    executor = build_executor(runtime)
    executor.ensure_runtime()
    for app_id in selected_ids(runtime):
        executor.pull(app_id, runtime.version_lock.selected(app_id, runtime.catalog, runtime.config))
    return 0


def cmd_start(runtime: Runtime, _args: argparse.Namespace) -> int:
    executor = build_executor(runtime)
    executor.ensure_runtime()
    status = runtime.storage.nas_status() if runtime.config["storage"].get("active_backend") == "nas" else None
    for app_id in selected_ids(runtime):
        installed = runtime.state.application(app_id)
        if not installed:
            continue
        if installed.get("uses_nas") and status and not status.available:
            runtime.ui.warning(f"{app_id}: no se arranca porque el NAS no está disponible")
            continue
        executor.start(app_id)
    return 0


def cmd_stop(runtime: Runtime, _args: argparse.Namespace) -> int:
    executor = build_executor(runtime)
    installed = [app_id for app_id, item in runtime.state.applications().items() if item and item.get("enabled") and app_id in runtime.catalog.modules]
    for app_id in reversed(runtime.catalog.topological_order(installed)):
        executor.stop(app_id)
    return 0


def cmd_backup(runtime: Runtime, args: argparse.Namespace) -> int:
    if getattr(args, "backup_init", False):
        with runtime.maintenance(600):
            result = runtime.backup.initialize_backend()
        if runtime.context.output_json:
            runtime.ui.json(result)
        else:
            runtime.ui.ok(
                f"Repositorio Restic preparado: {result['repository']} ({result['repository_id']})"
            )
        return 0
    app_id = getattr(args, "app_id", None)
    apps = [app_id] if app_id else [
        candidate
        for candidate in selected_ids(runtime)
        if runtime.state.application(candidate) and runtime.catalog.get(candidate).backup.get("supported")
    ]
    with runtime.maintenance(86400):
        for candidate in apps:
            result = runtime.backup.create(candidate)
            runtime.ui.ok(f"Backup de {candidate}: {result['path']}")
    return 0


def cmd_restore(runtime: Runtime, args: argparse.Namespace) -> int:
    with runtime.maintenance(86400):
        runtime.restore.restore(args.app_id, args.source, verify_only=args.verify_only)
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
    if runtime.state.application("nginx-proxy-manager"):
        with runtime.maintenance(3600):
            DomainManager(runtime.context, runtime.config_store, runtime.config, runtime.catalog, runtime.state, runtime.docker, runtime.secrets, runtime.hooks, runtime.backup, runtime.logger).apply()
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


def cmd_operations(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.operations_action or "list"
    if action == "list":
        records = runtime.state.operations(
            limit=getattr(args, "limit", 20),
            command=getattr(args, "operation_command", None),
        )
        if runtime.context.output_json:
            runtime.ui.json([record.as_dict() for record in records])
        else:
            runtime.ui.table(
                ["ID", "Comando", "Estado", "Inicio", "Aplicación", "Paso"],
                [
                    (
                        record.operation_id, record.command, record.status, record.started_at,
                        record.current_app or "—", record.current_step or "—",
                    )
                    for record in records
                ],
            )
        return 0
    if action == "show":
        record = runtime.state.operation(args.operation_id)
        if record is None:
            raise ValidationError(f"Operación desconocida: {args.operation_id}")
        steps = runtime.state.operation_steps(record.operation_id)
        if runtime.context.output_json:
            runtime.ui.json({"operation": record.as_dict(), "steps": [step.as_dict() for step in steps]})
        else:
            runtime.ui.table(
                ["Campo", "Valor"],
                [(key, value if value is not None else "—") for key, value in record.as_dict().items() if key not in {"plan", "preconditions"}],
            )
            runtime.ui.table(
                ["Aplicación", "Paso", "Estado", "Detalle"],
                [(step.app_id or "—", step.step, step.status, step.detail or "—") for step in steps],
            )
        return 0
    if action == "resume":
        if not runtime.context.assume_yes and not confirm(runtime.context, "¿Reanudar la operación?", False):
            raise CancelledError()
        with runtime.maintenance(86400):
            new_id = _operation_coordinator(runtime).resume(args.operation_id)
        runtime.ui.ok("No quedan aplicaciones pendientes" if new_id is None else f"Reanudada como {new_id}")
        return 0
    if action == "rollback":
        if not runtime.context.assume_yes and not confirm(
            runtime.context,
            "¿Ejecutar el rollback histórico? Se restaurarán versiones y datos anteriores",
            False,
        ):
            raise CancelledError()
        with runtime.maintenance(86400):
            rollback_id = _operation_coordinator(runtime).rollback(args.operation_id)
        reload_runtime(runtime)
        runtime.ui.ok(f"Rollback completado: {rollback_id}")
        return 0
    raise ValidationError(f"Subcomando operations desconocido: {action}")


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
