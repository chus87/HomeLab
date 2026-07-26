from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import cast

from ..atomic import atomic_write_text
from ..config_validation import validate_config
from ..errors import ConfigurationError, ValidationError
from ..models.configuration import AccessMode
from ..operations.domains import validate_domain
from ..runtime import Runtime
from ..types import JsonValue
from ..use_cases import ConfigurationUseCase
from .common import confirm, ensure_admin, prompt, reload_runtime, selected_ids


def _use_case(runtime: Runtime) -> ConfigurationUseCase:
    return ConfigurationUseCase(runtime.catalog)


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
                runtime.runner.run(
                    [str(runtime.context.source_root / "system/mount-nas.sh")],
                    capture=False,
                    timeout=3600,
                )
                mounts = runtime.storage.network_mounts()
            if not mounts:
                raise ConfigurationError("No hay ningún NAS montado")
        storage = runtime.settings.storage.to_mapping()
        storage["mode"] = mode
        storage["pinned"] = False
        storage = runtime.storage.configure_automatic(storage)

    use_case = _use_case(runtime)
    runtime.config_store.update_settings(
        lambda settings: use_case.set_storage(settings, storage)
    )
    reload_runtime(runtime)
    runtime.ui.ok(
        f"Backend fijado: {storage['active_backend']}; backups: {storage['backup_root']}"
    )
    return 0


def configure_backup(runtime: Runtime) -> None:
    current = runtime.settings.backup
    backend = prompt(
        runtime.context,
        "Backend de backups (filesystem/restic)",
        current.backend,
    ).lower()
    if backend not in {"filesystem", "restic"}:
        raise ValidationError("Backend de backup no válido")
    repository = current.restic_repository
    password_file = current.restic_password_file
    if backend == "restic":
        repository = prompt(
            runtime.context,
            "Repositorio Restic",
            repository or str(Path(runtime.settings.storage.backup_root) / "restic"),
        )
        password_file = prompt(
            runtime.context,
            "Fichero de contraseña Restic",
            password_file or str(runtime.context.paths.secrets_dir / "restic-password"),
        )
        path = Path(password_file)
        if not path.exists():
            password = prompt(runtime.context, "Contraseña nueva de Restic", secret=True)
            if not password:
                raise ConfigurationError("La contraseña Restic no puede quedar vacía")
            if "\n" in password or "\r" in password:
                raise ValidationError("La contraseña Restic contiene saltos de línea")
            atomic_write_text(path, password + "\n", mode=0o600)

    use_case = _use_case(runtime)
    runtime.config_store.update_settings(
        lambda settings: use_case.set_backup(
            settings,
            backend=backend,
            repository=repository,
            password_file=password_file,
        )
    )
    reload_runtime(runtime)


def configure_domains(runtime: Runtime) -> None:
    ensure_admin(runtime)
    base = prompt(
        runtime.context,
        "Dominio base DuckDNS (vacío = sin automatizar certificado)",
        runtime.settings.duckdns.base_domain,
    )
    if base:
        base = validate_domain(base)
    use_case = _use_case(runtime)
    runtime.config_store.update_settings(
        lambda settings: use_case.set_duckdns(settings, base_domain=base)
    )
    reload_runtime(runtime)

    for app_id in selected_ids(runtime):
        module = runtime.catalog.get(app_id)
        if not module.proxy.enabled or app_id == "nginx-proxy-manager":
            continue
        item = runtime.settings.application(app_id)
        proposed = item.domain or (f"{module.dns_prefix}.{base}" if base else "")
        domain = prompt(runtime.context, f"{module.name} - dominio (vacío = omitir)", proposed)
        access: AccessMode = "none"
        if domain:
            domain = validate_domain(domain)
            raw = prompt(
                runtime.context,
                "Acceso P=público, L=LAN, N=no publicar",
                item.access or module.proxy.default_access,
            ).lower()
            normalized = {
                "p": "public",
                "public": "public",
                "l": "lan",
                "lan": "lan",
                "n": "none",
                "none": "none",
            }.get(raw)
            if normalized is None:
                raise ValidationError("Nivel de acceso no válido")
            access = cast(AccessMode, normalized)
        runtime.config_store.update_settings(
            lambda settings, app_id=app_id, domain=domain, access=access: use_case.set_application_domain(
                settings,
                app_id=app_id,
                domain=domain,
                access=access,
            )
        )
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
        path = tuple(part for part in args.key.split(".") if part)
        try:
            value = cast(JsonValue, json.loads(args.value))
        except json.JSONDecodeError:
            value = args.value
        use_case = _use_case(runtime)
        runtime.config_store.update_settings(
            lambda settings: use_case.set_json_path(settings, path=path, value=value)
        )
        reload_runtime(runtime)
        return 0
    raise ValidationError(f"Subcomando config desconocido: {action}")
