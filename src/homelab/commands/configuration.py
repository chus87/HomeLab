from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from ..config import validate_config
from ..errors import ConfigurationError, ValidationError
from ..operations.domains import validate_domain
from ..runtime import Runtime
from .common import confirm, ensure_admin, prompt, reload_runtime, selected_ids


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

    runtime.config_store.update(mutate)
    reload_runtime(runtime)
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

    runtime.config_store.update(mutate)
    reload_runtime(runtime)


def configure_domains(runtime: Runtime) -> None:
    ensure_admin(runtime)
    base = prompt(runtime.context, "Dominio base DuckDNS (vacío = sin automatizar certificado)", runtime.config["duckdns"].get("base_domain", ""))
    if base:
        base = validate_domain(base)

    def mutate_base(data: dict[str, Any]) -> dict[str, Any]:
        data["duckdns"] = {"base_domain": base, "enabled": bool(base)}
        return data

    runtime.config_store.update(mutate_base)
    reload_runtime(runtime)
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

        runtime.config_store.update(mutate)
    reload_runtime(runtime)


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

        runtime.config_store.update(mutate)
        reload_runtime(runtime)
        return 0
    raise ValidationError(f"Subcomando config desconocido: {action}")
