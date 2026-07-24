from __future__ import annotations

import argparse
import getpass
import grp
import ipaddress
import json
import os
import re
import shutil
import signal
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .catalog import Catalog
from .cli_parser import build_parser
from .config import ConfigStore, validate_config
from .context import AppContext
from .db import StateStore
from .doctor import Doctor
from .errors import CancelledError, ConfigurationError, HomelabError, ValidationError
from .integrations import DuckDnsClient, GitHubReleaseClient
from .locks import file_lock
from .logging import configure_logging
from .operations.apply import ApplicationExecutor
from .operations.backup import BackupManager
from .operations.domains import DomainManager, validate_domain
from .operations.health import HealthChecker
from .operations.hooks import HookExecutor
from .operations.nas_watch import NasWatcher
from .operations.restore import RestoreManager
from .planning import Planner
from .runner import CommandRunner
from .self_runtime import RuntimeManager
from .services import CredentialExporter, DockerService, SecretStore
from .storage import StorageManager
from .systemd import SystemdInstaller
from .ui import Ui
from .versions import VersionLockStore, image_references, normalize_version


class Runtime:
    def __init__(self, context: AppContext, ui: Ui) -> None:
        self.context = context
        self.ui = ui
        context.paths.prepare()
        self.logger = configure_logging(context.paths.logs_dir, verbose=context.verbose, json_only=context.output_json)
        self.runner = CommandRunner(dry_run=context.dry_run, logger=self.logger)
        self.config_store = ConfigStore(context.paths.config_file, context.paths.user, context.paths.home)
        self.config = self.config_store.load()
        self.catalog = Catalog(context.source_root / "apps").load()
        self._ensure_app_defaults()
        self.version_lock = VersionLockStore(context.paths.versions_lock, __version__)
        self.lock_data = self.version_lock.load()
        self.state = StateStore(context.paths.state_db, context.paths.legacy_state_file).open()
        self.docker = DockerService(self.runner, self.logger)
        self.storage = StorageManager(context, self.config, self.runner, self.logger)
        self.secrets = SecretStore(context.paths.secrets_dir)
        self.hooks = HookExecutor(context, self.config, self.catalog, self.runner, self.logger)
        self.health = HealthChecker(self.catalog, self.docker, self.hooks, self.state, self.config)
        self.backup = BackupManager(context, self.config, self.catalog, self.state, self.hooks, self.docker, self.runner, self.storage, self.logger)
        self.restore = RestoreManager(context, self.config, self.catalog, self.state, self.backup, self.hooks, self.health, self.docker, self.storage, self.logger)

    def close(self) -> None:
        self.state.close()

    def refresh_config(self) -> None:
        self.config = self.config_store.load()
        self.storage.config = self.config
        self.hooks.config = self.config
        self.health.config = self.config
        self.backup.refresh_config(self.config)
        self.restore.config = self.config

    def _ensure_app_defaults(self) -> None:
        changed = False
        data = self.config
        apps = data.setdefault("apps", {})
        for app_id, module in self.catalog.active().items():
            if app_id not in apps:
                apps[app_id] = {
                    "selected": False,
                    "version": module.versions.recommended,
                    "domain": "",
                    "access": module.proxy.default_access if module.proxy.enabled else "none",
                    "uses_nas": False,
                    "storage_paths": {},
                }
                changed = True
            else:
                item = apps[app_id]
                defaults = {
                    "version": module.versions.recommended,
                    "domain": "",
                    "access": module.proxy.default_access if module.proxy.enabled else "none",
                    "uses_nas": False,
                    "storage_paths": {},
                }
                for key, value in defaults.items():
                    if key not in item:
                        item[key] = value
                        changed = True
        if changed:
            self.config_store.save(data)
            self.config = data

    def maintenance(self, timeout: float = 1800):
        return file_lock(self.context.paths.locks_dir / "maintenance.lock", timeout=timeout)


def source_root() -> Path:
    configured = os.environ.get("HOMELAB_ROOT")
    if configured:
        return Path(configured).resolve()
    return Path(__file__).resolve().parents[2]


def confirm(context: AppContext, prompt: str, default: bool = False) -> bool:
    if context.assume_yes:
        return True
    if context.non_interactive or not sys.stdin.isatty():
        return default
    suffix = "[S/n]" if default else "[s/N]"
    answer = input(f"{prompt} {suffix}: ").strip().lower()
    if not answer:
        return default
    return answer in {"s", "si", "sí", "y", "yes"}


def prompt(context: AppContext, text: str, default: str = "", *, secret: bool = False) -> str:
    if context.non_interactive or not sys.stdin.isatty():
        return default
    label = f"{text} [{default}]" if default else text
    value = getpass.getpass(label + ": ") if secret else input(label + ": ")
    return value.strip() or default


def valid_email(value: str) -> bool:
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value)) and value.lower() not in {"admin@example.com", "correo@ejemplo.com"}


def detect_network(runtime: Runtime) -> None:
    route = runtime.runner.run(["ip", "-4", "route", "get", "1.1.1.1"], check=False)
    server_ip = ""
    interface = ""
    parts = route.stdout.split()
    for index, part in enumerate(parts):
        if part == "src" and index + 1 < len(parts):
            server_ip = parts[index + 1]
        elif part == "dev" and index + 1 < len(parts):
            interface = parts[index + 1]
    lan_subnet = ""
    if interface:
        addresses = runtime.runner.run(["ip", "-o", "-4", "addr", "show", "dev", interface, "scope", "global"], check=False).stdout.split()
        for token in addresses:
            if "/" in token and token[0].isdigit():
                try:
                    lan_subnet = str(ipaddress.ip_interface(token).network)
                except ValueError:
                    pass
                break
    if not server_ip:
        return

    def mutate(data: dict[str, Any]) -> dict[str, Any]:
        data["network"]["server_ip"] = server_ip
        if lan_subnet:
            data["network"]["lan_subnet"] = lan_subnet
        return data

    runtime.config = runtime.config_store.update(mutate)
    runtime.refresh_config()


def ensure_admin(runtime: Runtime) -> None:
    email = str(runtime.config["admin"].get("email", ""))
    while not valid_email(email):
        if runtime.context.non_interactive:
            raise ConfigurationError("Configura un correo administrativo real")
        email = prompt(runtime.context, "Correo administrativo", email).lower()
        if not valid_email(email):
            runtime.ui.warning("Introduce un correo real; no se admiten direcciones de ejemplo")
    user = prompt(runtime.context, "Usuario administrativo", str(runtime.config["admin"].get("user", "admin")))
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", user):
        raise ValidationError("Usuario administrativo no válido")

    def mutate(data: dict[str, Any]) -> dict[str, Any]:
        data["admin"] = {"user": user, "email": email}
        return data

    runtime.config = runtime.config_store.update(mutate)
    runtime.refresh_config()


def cmd_catalog(runtime: Runtime, _args: argparse.Namespace) -> int:
    rows = [
        (module.id, module.name, module.category, module.status, module.versions.recommended, module.description)
        for module in sorted(runtime.catalog.modules.values(), key=lambda item: (item.order, item.name.lower()))
    ]
    if runtime.context.output_json:
        runtime.ui.json([{"id": row[0], "name": row[1], "category": row[2], "status": row[3], "recommended": row[4], "description": row[5]} for row in rows])
    else:
        runtime.ui.table(["ID", "Aplicación", "Categoría", "Estado", "Recomendada", "Descripción"], rows)
    return 0


def parse_selection(value: str, maximum: int) -> set[int] | None:
    cleaned = value.replace(" ", "")
    if not cleaned:
        return None
    if cleaned.upper() == "A":
        return set(range(1, maximum + 1))
    if cleaned.upper() == "N":
        return set()
    result: set[int] = set()
    for token in cleaned.split(","):
        if re.fullmatch(r"\d+-\d+", token):
            start, end = (int(part) for part in token.split("-", 1))
            result.update(index for index in range(start, end + 1) if 1 <= index <= maximum)
        elif token.isdigit() and 1 <= int(token) <= maximum:
            result.add(int(token))
    return result


def selected_ids(runtime: Runtime) -> list[str]:
    requested = [app_id for app_id, item in runtime.config["apps"].items() if item.get("selected") and app_id in runtime.catalog.active()]
    return runtime.catalog.topological_order(requested)


def cmd_apps(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.apps_action or "select"
    active = sorted(runtime.catalog.active().values(), key=lambda item: (item.order, item.name.lower()))
    if action == "list":
        rows = []
        installed = runtime.state.applications()
        for module in active:
            item = runtime.config["apps"][module.id]
            rows.append((module.id, "sí" if item["selected"] else "no", installed.get(module.id, {}).get("version", "—") if installed.get(module.id) else "—", module.name))
        runtime.ui.table(["ID", "Seleccionada", "Instalada", "Aplicación"], rows)
        return 0
    if action == "enabled":
        for app_id in selected_ids(runtime):
            runtime.ui.print(app_id)
        return 0
    if action in {"enable", "disable"}:
        if not args.app_ids:
            raise ValidationError(f"apps {action} necesita una aplicación")
        selected = action == "enable"

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            for app_id in args.app_ids:
                runtime.catalog.get(app_id)
                data["apps"][app_id]["selected"] = selected
            if selected:
                closure = runtime.catalog.closure(app_id for app_id, item in data["apps"].items() if item.get("selected"))
                for app_id in closure:
                    data["apps"][app_id]["selected"] = True
            return data

        runtime.config = runtime.config_store.update(mutate)
        for app_id in args.app_ids:
            if runtime.state.application(app_id):
                runtime.state.set_application_enabled(app_id, selected)
        runtime.refresh_config()
        return 0
    if runtime.context.non_interactive:
        raise ConfigurationError("apps select requiere una terminal interactiva")
    runtime.ui.header("SELECCIÓN DE APLICACIONES")
    installed = runtime.state.applications()
    rows = []
    for index, module in enumerate(active, 1):
        item = runtime.config["apps"][module.id]
        rows.append((index, "X" if item["selected"] else " ", module.name, installed.get(module.id, {}).get("version", "") if installed.get(module.id) else "", module.description))
    runtime.ui.table(["Nº", "", "Aplicación", "Instalada", "Descripción"], rows)
    choice = input("Números/rangos (1,3-5), A=todas, N=ninguna, Enter=mantener: ")
    selection = parse_selection(choice, len(active))
    if selection is None:
        return 0

    def mutate(data: dict[str, Any]) -> dict[str, Any]:
        for index, module in enumerate(active, 1):
            data["apps"][module.id]["selected"] = index in selection
        closure = runtime.catalog.closure(app_id for app_id, item in data["apps"].items() if item.get("selected"))
        for app_id in closure:
            data["apps"][app_id]["selected"] = True
        return data

    runtime.config = runtime.config_store.update(mutate)
    runtime.refresh_config()
    runtime.ui.ok("Selección guardada")
    return 0


def latest_for(runtime: Runtime, app_id: str) -> str:
    module = runtime.catalog.get(app_id)
    provider = module.versions.provider_type
    if provider == "static" or not module.versions.repository:
        return module.versions.recommended
    release = GitHubReleaseClient(runtime.context.paths.cache_dir, runtime.logger).latest(
        module.versions.repository, include_prereleases=module.versions.include_prereleases
    )
    tag = str(release.get("tag_name") or release.get("name") or "")
    if not tag:
        raise ConfigurationError(f"No se pudo determinar la última versión de {app_id}")
    return normalize_version(tag, strip_prefix=module.versions.strip_prefix, append_suffix=module.versions.append_suffix)


def cmd_versions(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.versions_action or "list"
    apps = selected_ids(runtime) or list(runtime.catalog.active())
    if action in {"list", "check", "refresh"}:
        rows = []
        for app_id in apps:
            module = runtime.catalog.get(app_id)
            installed = runtime.state.application(app_id)
            selected = runtime.version_lock.selected(app_id, runtime.catalog, runtime.config)
            latest = "—"
            if action in {"check", "refresh"}:
                try:
                    latest = latest_for(runtime, app_id)
                except Exception as exc:
                    latest = f"ERROR: {exc}"
            rows.append((app_id, installed["version"] if installed else "—", module.versions.recommended, selected, latest))
        runtime.ui.table(["Aplicación", "Instalada", "Recomendada", "Seleccionada", "Última"], rows)
        return 0
    if action == "set":
        app_id = args.app_id
        choice = args.version
        module = runtime.catalog.get(app_id)
        version = module.versions.recommended if choice == "recommended" else latest_for(runtime, app_id) if choice == "latest" else choice

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            data["apps"][app_id]["version"] = version
            return data

        runtime.config = runtime.config_store.update(mutate)
        runtime.refresh_config()
        runtime.ui.ok(f"{app_id}: versión seleccionada {version}")
        return 0
    if action == "select":
        if runtime.context.non_interactive:
            raise ConfigurationError("versions select requiere una terminal")
        for app_id in selected_ids(runtime):
            module = runtime.catalog.get(app_id)
            current = runtime.version_lock.selected(app_id, runtime.catalog, runtime.config)
            runtime.ui.print(f"\n{module.name}: actual={current}, recomendada={module.versions.recommended}")
            value = input("Enter=mantener, R=recomendada, L=última, o escribe versión: ").strip()
            if not value:
                continue
            if value.upper() == "R":
                version = module.versions.recommended
            elif value.upper() == "L":
                version = latest_for(runtime, app_id)
            else:
                version = value

            def mutate(data: dict[str, Any], app_id=app_id, version=version) -> dict[str, Any]:
                data["apps"][app_id]["version"] = version
                return data

            runtime.config = runtime.config_store.update(mutate)
        runtime.refresh_config()
        return 0
    raise ValidationError(f"Subcomando versions desconocido: {action}")


def cmd_storage(runtime: Runtime, _args: argparse.Namespace) -> int:
    if runtime.context.non_interactive:
        storage = runtime.storage.configure_automatic()
    else:
        mounts = runtime.storage.network_mounts()
        runtime.ui.header("ALMACENAMIENTO")
        runtime.ui.print("1) Automático: NAS para datos grandes si existe; local en caso contrario")
        runtime.ui.print("2) Todo local")
        runtime.ui.print("3) Híbrido con NAS")
        choice = prompt(runtime.context, "Modo", "1")
        mode = {"1": "auto", "2": "local", "3": "hybrid"}.get(choice, "auto")
        if mode == "hybrid" and not mounts:
            if confirm(runtime.context, "No hay NAS montado. ¿Ejecutar el asistente de montaje?", True):
                runtime.runner.run([str(runtime.context.source_root / "system/mount-nas.sh")], capture=False, timeout=3600)
                mounts = runtime.storage.network_mounts()
            if not mounts:
                raise ConfigurationError("No hay ningún NAS montado")
        storage = dict(runtime.config["storage"])
        storage["mode"] = mode
        storage["pinned"] = False
        runtime.storage.config = {**runtime.config, "storage": storage}
        storage = runtime.storage.configure_automatic()

    def mutate(data: dict[str, Any]) -> dict[str, Any]:
        data["storage"] = storage
        return data

    runtime.config = runtime.config_store.update(mutate)
    runtime.refresh_config()
    runtime.ui.ok(f"Backend fijado: {storage['active_backend']}; backups: {storage['backup_root']}")
    return 0


def configure_backup(runtime: Runtime) -> None:
    backend = prompt(runtime.context, "Backend de backups (filesystem/restic)", runtime.config["backup"]["backend"]).lower()
    if backend not in {"filesystem", "restic"}:
        raise ValidationError("Backend de backup no válido")
    repository = runtime.config["backup"].get("restic_repository", "")
    password_file = runtime.config["backup"].get("restic_password_file", "")
    if backend == "restic":
        repository = prompt(runtime.context, "Repositorio Restic", repository or str(Path(runtime.config["storage"]["backup_root"]) / "restic"))
        password_file = prompt(runtime.context, "Fichero de contraseña Restic", password_file or str(runtime.context.paths.secrets_dir / "restic-password"))
        path = Path(password_file)
        if not path.exists():
            password = prompt(runtime.context, "Contraseña nueva de Restic", secret=True)
            if not password:
                raise ConfigurationError("La contraseña Restic no puede quedar vacía")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(password + "\n", encoding="utf-8")
            os.chmod(path, 0o600)

    def mutate(data: dict[str, Any]) -> dict[str, Any]:
        data["backup"]["backend"] = backend
        data["backup"]["restic_repository"] = repository
        data["backup"]["restic_password_file"] = password_file
        return data

    runtime.config = runtime.config_store.update(mutate)
    runtime.refresh_config()


def configure_domains(runtime: Runtime) -> None:
    ensure_admin(runtime)
    base = prompt(runtime.context, "Dominio base DuckDNS (vacío = sin automatizar certificado)", runtime.config["duckdns"].get("base_domain", ""))
    if base:
        base = validate_domain(base)

    def mutate_base(data: dict[str, Any]) -> dict[str, Any]:
        data["duckdns"] = {"base_domain": base, "enabled": bool(base)}
        return data

    runtime.config = runtime.config_store.update(mutate_base)
    runtime.refresh_config()
    for app_id in selected_ids(runtime):
        module = runtime.catalog.get(app_id)
        if not module.proxy.enabled or app_id == "nginx-proxy-manager":
            continue
        item = runtime.config["apps"][app_id]
        proposed = item.get("domain") or (f"{module.dns_prefix}.{base}" if base else "")
        domain = prompt(runtime.context, f"{module.name} - dominio (vacío = omitir)", proposed)
        access = "none"
        if domain:
            domain = validate_domain(domain)
            raw = prompt(runtime.context, "Acceso P=público, L=LAN, N=no publicar", item.get("access", module.proxy.default_access)).lower()
            access = {"p": "public", "public": "public", "l": "lan", "lan": "lan", "n": "none", "none": "none"}.get(raw)
            if access is None:
                raise ValidationError("Nivel de acceso no válido")

        def mutate(data: dict[str, Any], app_id=app_id, domain=domain, access=access) -> dict[str, Any]:
            data["apps"][app_id]["domain"] = domain
            data["apps"][app_id]["access"] = access
            return data

        runtime.config = runtime.config_store.update(mutate)
    runtime.refresh_config()


def cmd_plan(runtime: Runtime, _args: argparse.Namespace) -> int:
    planner = Planner(runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage)
    plan = planner.build()
    data = planner.as_dict(plan)
    if runtime.context.output_json:
        runtime.ui.json(data)
    else:
        rows = []
        for item in plan.applications:
            paths = ", ".join(f"{storage.resource_id}:{storage.backend}" for storage in item.storage) or "—"
            rows.append((item.app_id, item.action, item.current_version or "—", item.target_version, paths, item.domain.domain if item.domain else "—"))
        runtime.ui.table(["Aplicación", "Acción", "Actual", "Objetivo", "Almacenamiento", "Dominio"], rows)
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


def cmd_apply(runtime: Runtime, _args: argparse.Namespace) -> int:
    detect_network(runtime)
    ensure_admin(runtime)
    if not runtime.config["storage"].get("pinned"):
        storage = runtime.storage.configure_automatic()

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            data["storage"] = storage
            return data

        runtime.config = runtime.config_store.update(mutate)
        runtime.refresh_config()
    planner = Planner(runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage)
    plan = planner.build()
    if not runtime.context.assume_yes and not confirm(runtime.context, "¿Aplicar el plan?", False):
        raise CancelledError()
    with runtime.maintenance(86400):
        executor = build_executor(runtime)
        executor.execute(plan)
        runtime.refresh_config()
        if any(item.get("domain") and item.get("access") != "none" for item in runtime.config["apps"].values()) and runtime.state.application("nginx-proxy-manager"):
            manager = DomainManager(runtime.context, runtime.config_store, runtime.config, runtime.catalog, runtime.state, runtime.docker, runtime.secrets, runtime.hooks, runtime.backup, runtime.logger)
            manager.apply()
        CredentialExporter(runtime.context.paths.credentials_file, runtime.context.paths.user, runtime.config, runtime.catalog, runtime.state, runtime.secrets).write()
    runtime.ui.ok("Plan aplicado correctamente")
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


def cmd_config(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.config_action or "show"
    if action == "show":
        runtime.ui.json(runtime.config)
        return 0
    if action == "validate":
        validate_config(runtime.config)
        runtime.ui.ok("Configuración válida")
        return 0
    if action == "set":
        path = args.key.split(".")
        try:
            value = json.loads(args.value)
        except json.JSONDecodeError:
            value = args.value

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            target: dict[str, Any] = data
            for part in path[:-1]:
                target = target.setdefault(part, {})
            target[path[-1]] = value
            return data

        runtime.config = runtime.config_store.update(mutate)
        runtime.refresh_config()
        return 0
    raise ValidationError(f"Subcomando config desconocido: {action}")


def cmd_guided(runtime: Runtime, _args: argparse.Namespace) -> int:
    runtime.ui.header("INSTALACIÓN GUIADA")
    cmd_doctor(runtime, argparse.Namespace(mode="preflight"))
    if confirm(runtime.context, "¿Revisar o configurar la IP fija?", True):
        runtime.runner.run([str(runtime.context.source_root / "system/configure-ip.sh")], capture=False, timeout=3600)
        detect_network(runtime)
    cmd_storage(runtime, argparse.Namespace())
    if confirm(runtime.context, "¿Configurar ahora el sistema de backups?", True):
        configure_backup(runtime)
    cmd_apps(runtime, argparse.Namespace(apps_action="select", app_ids=[]))
    cmd_versions(runtime, argparse.Namespace(versions_action="select", app_id=None, version=None))
    configure_domains(runtime)
    cmd_plan(runtime, argparse.Namespace())
    if confirm(runtime.context, "¿Aplicar el plan mostrado?", False):
        cmd_apply(runtime, argparse.Namespace())
        if confirm(runtime.context, "¿Instalar el comando permanente y tareas programadas?", True):
            cmd_timers(runtime, argparse.Namespace())
    return 0


def main_menu(runtime: Runtime) -> int:
    while True:
        runtime.ui.header(f"HOMELAB INSTALLER {__version__}")
        runtime.ui.print(
            """INSTALACIÓN
  1) Diagnóstico previo
  2) Configurar IP fija
  3) Configurar almacenamiento/NAS
  4) Seleccionar aplicaciones
  5) Consultar y seleccionar versiones
  6) Configurar dominios y certificados
  7) Mostrar plan
  8) Aplicar o reanudar plan

MANTENIMIENTO
  9) Arrancar aplicaciones
 10) Detener aplicaciones
 11) Descargar imágenes
 12) Ejecutar backup
 13) Instalar/reparar tareas programadas
 14) Diagnóstico completo
 15) Catálogo
 16) Configurar backup
 17) Restaurar
 18) Runtime permanente

 A) Instalación guiada
 Q) Salir"""
        )
        choice = input("Opción: ").strip().upper()
        if choice == "Q":
            return 0
        try:
            mapping = {
                "1": lambda: cmd_doctor(runtime, argparse.Namespace(mode="preflight")),
                "2": lambda: runtime.runner.run([str(runtime.context.source_root / "system/configure-ip.sh")], capture=False, timeout=3600),
                "3": lambda: cmd_storage(runtime, argparse.Namespace()),
                "4": lambda: cmd_apps(runtime, argparse.Namespace(apps_action="select", app_ids=[])),
                "5": lambda: cmd_versions(runtime, argparse.Namespace(versions_action="select", app_id=None, version=None)),
                "6": lambda: cmd_domains(runtime, argparse.Namespace(configure=True)),
                "7": lambda: cmd_plan(runtime, argparse.Namespace()),
                "8": lambda: cmd_apply(runtime, argparse.Namespace()),
                "9": lambda: cmd_start(runtime, argparse.Namespace()),
                "10": lambda: cmd_stop(runtime, argparse.Namespace()),
                "11": lambda: cmd_pull(runtime, argparse.Namespace()),
                "12": lambda: cmd_backup(runtime, argparse.Namespace(app_id=None)),
                "13": lambda: cmd_timers(runtime, argparse.Namespace()),
                "14": lambda: cmd_doctor(runtime, argparse.Namespace(mode="full")),
                "15": lambda: cmd_catalog(runtime, argparse.Namespace()),
                "16": lambda: configure_backup(runtime),
                "18": lambda: cmd_self(runtime, argparse.Namespace(self_action="status", keep=3)),
                "A": lambda: cmd_guided(runtime, argparse.Namespace()),
            }
            if choice == "17":
                app_id = input("Aplicación: ").strip()
                source = input("Ruta o snapshot: ").strip()
                cmd_restore(runtime, argparse.Namespace(app_id=app_id, source=source, verify_only=False))
            elif choice in mapping:
                mapping[choice]()
            else:
                runtime.ui.warning("Opción no válida")
        except HomelabError as exc:
            runtime.ui.error(str(exc))
        if sys.stdin.isatty():
            input("Pulsa Enter para continuar...")


def run_development_command(context: AppContext, command: str, args: argparse.Namespace) -> int:
    runner = CommandRunner(dry_run=context.dry_run)
    root = context.source_root
    if command == "validate":
        result = runner.run([str(root / "tests/validate.sh"), args.suite], capture=False, check=False, timeout=7200)
        return result.returncode
    if command == "validate-app":
        return runner.run([sys.executable, str(root / "tools/validate.py"), "--app", args.app_id], capture=False, check=False).returncode
    if command == "test-app":
        return runner.run([str(root / "tests/test-app.sh"), args.app_id, args.mode], capture=False, check=False, timeout=1800).returncode
    if command == "docs":
        runner.run([sys.executable, str(root / "tools/generate_docs.py")], capture=False)
        return 0
    if command == "scaffold":
        target = root / "apps" / args.app_id
        if target.exists():
            raise ValidationError(f"Ya existe {target}")
        template = root / "templates/apps" / args.template
        if not template.is_dir():
            raise ValidationError(f"Plantilla desconocida: {args.template}")
        shutil.copytree(template, target)
        command_line = [sys.executable, str(root / "tools/scaffold.py"), str(target), args.app_id]
        for key, value in (("name", args.name), ("description", args.description), ("category", args.category), ("homepage", args.homepage), ("image", args.image), ("repository", args.repository), ("provider", args.provider), ("recommended", args.recommended)):
            if value is not None:
                command_line += [f"--{key}", str(value)]
        if args.port is not None:
            command_line += ["--port", str(args.port)]
        runner.run(command_line)
        for hook in (target / "hooks").glob("*.sh"):
            hook.chmod(0o755)
        return 0
    raise ValidationError(f"Comando de desarrollo desconocido: {command}")


def dispatch(runtime: Runtime, args: argparse.Namespace) -> int:
    command = args.command or "menu"
    handlers = {
        "menu": lambda: main_menu(runtime),
        "guided": lambda: cmd_guided(runtime, args),
        "plan": lambda: cmd_plan(runtime, args),
        "apply": lambda: cmd_apply(runtime, args),
        "apps": lambda: cmd_apps(runtime, args),
        "versions": lambda: cmd_versions(runtime, args),
        "storage": lambda: cmd_storage(runtime, args),
        "domains": lambda: cmd_domains(runtime, args),
        "pull": lambda: cmd_pull(runtime, args),
        "start": lambda: cmd_start(runtime, args),
        "stop": lambda: cmd_stop(runtime, args),
        "backup": lambda: cmd_backup(runtime, args),
        "restore": lambda: cmd_restore(runtime, args),
        "doctor": lambda: cmd_doctor(runtime, args),
        "status": lambda: cmd_doctor(runtime, args),
        "timers": lambda: cmd_timers(runtime, args),
        "config": lambda: cmd_config(runtime, args),
        "catalog": lambda: cmd_catalog(runtime, args),
        "self": lambda: cmd_self(runtime, args),
        "install-self": lambda: cmd_self(runtime, argparse.Namespace(self_action="install", keep=3)),
        "ip": lambda: runtime.runner.run([str(runtime.context.source_root / "system/configure-ip.sh")], capture=False, timeout=3600).returncode,
        "nas": lambda: runtime.runner.run([str(runtime.context.source_root / "system/mount-nas.sh")], capture=False, timeout=3600).returncode,
        "internal": lambda: cmd_internal(runtime, args),
        "legacy": lambda: runtime.runner.run([str(runtime.context.source_root / "compat/v31/homelab-legacy.sh"), *args.legacy_args], capture=False, check=False).returncode,
    }
    return int(handlers[command]())


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = source_root()
    context = AppContext.build(
        root,
        config_override=args.config,
        dry_run=args.dry_run,
        non_interactive=args.non_interactive,
        assume_yes=args.yes,
        output_json=args.json,
        allow_insecure_permissions=args.allow_insecure_permissions,
        verbose=args.verbose,
    )
    root_duckdns = os.geteuid() == 0 and args.command == "internal" and args.internal_action == "duckdns-update"
    if os.geteuid() == 0 and not root_duckdns:
        print("Ejecuta homelab como usuario normal, sin sudo.", file=sys.stderr)
        return 1
    ui = Ui(json_output=context.output_json)
    if root_duckdns:
        try:
            config_path = Path(args.config) if args.config else Path("/root/.config/homelab/config.json")
            data = json.loads(config_path.read_text(encoding="utf-8"))
            base = str(data.get("duckdns", {}).get("base_domain", ""))
            if base:
                DuckDnsClient(Path("/etc/homelab/secrets/duckdns-token")).update(base)
            return 0
        except Exception as exc:
            ui.error(str(exc))
            return 1
    development = {"validate", "validate-app", "test-app", "scaffold", "docs"}
    try:
        if args.command in development:
            return run_development_command(context, args.command, args)
        runtime = Runtime(context, ui)
        try:
            return dispatch(runtime, args)
        finally:
            runtime.close()
    except HomelabError as exc:
        ui.error(str(exc))
        return exc.exit_code
    except KeyboardInterrupt:
        ui.error("Operación interrumpida")
        return 6
    except Exception as exc:
        ui.error(f"Error no controlado: {type(exc).__name__}: {exc}")
        return 1
