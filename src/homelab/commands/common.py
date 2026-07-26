from __future__ import annotations

import getpass
import os
import re
import sys
from pathlib import Path

from ..context import AppContext
from ..errors import ConfigurationError, ValidationError
from ..integrations import GitHubReleaseClient
from ..runtime import Runtime
from ..use_cases import CatalogUseCase, ConfigurationUseCase, parse_network
from ..versions import normalize_version


def reload_runtime(runtime: Runtime) -> None:
    runtime.reload()


def source_root() -> Path:
    configured = os.environ.get("HOMELAB_ROOT")
    if configured:
        return Path(configured).resolve()
    return Path(__file__).resolve().parents[3]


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
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value)) and value.lower() not in {
        "admin@example.com",
        "correo@ejemplo.com",
    }


def detect_network(runtime: Runtime) -> None:
    route = runtime.runner.run(["ip", "-4", "route", "get", "1.1.1.1"], check=False)
    preliminary = parse_network(route.stdout)
    addresses = ""
    if preliminary.interface:
        addresses = runtime.runner.run(
            [
                "ip",
                "-o",
                "-4",
                "addr",
                "show",
                "dev",
                preliminary.interface,
                "scope",
                "global",
            ],
            check=False,
        ).stdout
    detection = parse_network(route.stdout, addresses)
    if not detection.server_ip:
        return
    use_case = ConfigurationUseCase(runtime.catalog)
    runtime.config_store.update_settings(
        lambda settings: use_case.set_network(settings, detection)
    )
    reload_runtime(runtime)


def ensure_admin(runtime: Runtime) -> None:
    email = runtime.settings.admin.email
    while not valid_email(email):
        if runtime.context.non_interactive:
            raise ConfigurationError("Configura un correo administrativo real")
        email = prompt(runtime.context, "Correo administrativo", email).lower()
        if not valid_email(email):
            runtime.ui.warning("Introduce un correo real; no se admiten direcciones de ejemplo")
    user = prompt(runtime.context, "Usuario administrativo", runtime.settings.admin.user)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", user):
        raise ValidationError("Usuario administrativo no válido")
    use_case = ConfigurationUseCase(runtime.catalog)
    runtime.config_store.update_settings(
        lambda settings: use_case.set_admin(settings, user=user, email=email)
    )
    reload_runtime(runtime)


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
    return list(CatalogUseCase(runtime.catalog).selected_ids(runtime.settings))


def latest_for(runtime: Runtime, app_id: str) -> str:
    module = runtime.catalog.get(app_id)
    provider = module.versions.provider_type
    if provider == "static" or not module.versions.repository:
        return module.versions.recommended
    release = GitHubReleaseClient(runtime.context.paths.cache_dir, runtime.logger).latest_release(
        module.versions.repository,
        include_prereleases=module.versions.include_prereleases,
    )
    tag = release.tag_name or release.name
    if not tag:
        raise ConfigurationError(f"No se pudo determinar la última versión de {app_id}")
    return normalize_version(
        tag,
        strip_prefix=module.versions.strip_prefix,
        append_suffix=module.versions.append_suffix,
    )
