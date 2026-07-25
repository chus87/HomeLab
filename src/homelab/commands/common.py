from __future__ import annotations

import getpass
import ipaddress
import os
import re
import sys
from pathlib import Path
from typing import Any

from ..context import AppContext
from ..errors import ConfigurationError, ValidationError
from ..integrations import GitHubReleaseClient
from ..runtime import Runtime
from ..versions import normalize_version


def reload_runtime(runtime: Runtime) -> None:
    reload_method = getattr(runtime, "reload", None)
    if callable(reload_method):
        reload_method()
        return
    store = getattr(runtime, "config_store", None)
    load_method = getattr(store, "load", None)
    if callable(load_method):
        runtime.config = load_method()
    elif hasattr(store, "data"):
        runtime.config = store.data
    refresh_method = getattr(runtime, "refresh_config", None)
    if callable(refresh_method):
        refresh_method()
        return
    raise RuntimeError("El runtime no permite recargar la configuración")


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

    runtime.config_store.update(mutate)
    reload_runtime(runtime)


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

    runtime.config_store.update(mutate)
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
    requested = [app_id for app_id, item in runtime.config["apps"].items() if item.get("selected") and app_id in runtime.catalog.active()]
    return runtime.catalog.topological_order(requested)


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
