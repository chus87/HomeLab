#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import stat
import sys
from pathlib import Path
from typing import Any

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parents[1]
APP_SCHEMA = json.loads((ROOT / "schemas/app.schema.json").read_text(encoding="utf-8"))
VERSIONS_SCHEMA = json.loads((ROOT / "schemas/versions.schema.json").read_text(encoding="utf-8"))
CONFIG_SCHEMA = json.loads((ROOT / "schemas/config.schema.json").read_text(encoding="utf-8"))
STATE_SCHEMA = json.loads((ROOT / "schemas/state.schema.json").read_text(encoding="utf-8"))
LOCK_SCHEMA = json.loads((ROOT / "schemas/lock.schema.json").read_text(encoding="utf-8"))
PLAN_SCHEMA = json.loads((ROOT / "schemas/plan.schema.json").read_text(encoding="utf-8"))

VAR_RE = re.compile(r"(?<!\$)\$\{([A-Z][A-Z0-9_]*)(?::[?+-][^}]*)?\}")
APP_ID_RE = re.compile(r"^[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?$")
RESOURCE_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]*_(?:MEMORY|PIDS)_LIMIT$")


class Validation:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warning(self, message: str) -> None:
        self.warnings.append(message)

    def finish(self) -> None:
        for item in self.warnings:
            print(f"AVISO: {item}", file=sys.stderr)
        if self.errors:
            for item in self.errors:
                print(f"ERROR: {item}", file=sys.stderr)
            raise SystemExit(1)


def load_json(path: Path, validation: Validation) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        validation.error(f"{path.relative_to(ROOT)}: JSON inválido: {exc}")
        return None
    if not isinstance(data, dict):
        validation.error(f"{path.relative_to(ROOT)}: debe contener un objeto JSON")
        return None
    return data


def validate_schema(data: dict[str, Any], schema: dict[str, Any], path: Path, validation: Validation) -> None:
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    for error in sorted(validator.iter_errors(data), key=lambda item: list(item.absolute_path)):
        location = ".".join(str(x) for x in error.absolute_path) or "<raíz>"
        validation.error(f"{path.relative_to(ROOT)}:{location}: {error.message}")


def hook_path(module_dir: Path, manifest: dict[str, Any], hook_name: str) -> Path | None:
    relative = manifest.get("hooks", {}).get(hook_name)
    return module_dir / relative if relative else None


def validate_module(module_dir: Path, all_ids: set[str], validation: Validation) -> dict[str, Any] | None:
    manifest_path = module_dir / "app.json"
    versions_path = module_dir / "versions.json"
    compose_path = module_dir / "compose.yaml"
    readme_path = module_dir / "README.md"

    manifest = load_json(manifest_path, validation)
    versions = load_json(versions_path, validation) if versions_path.exists() else None
    if manifest is None:
        return None
    validate_schema(manifest, APP_SCHEMA, manifest_path, validation)
    if versions is None:
        validation.error(f"{module_dir.name}: falta versions.json")
        return manifest
    validate_schema(versions, VERSIONS_SCHEMA, versions_path, validation)

    app_id = manifest.get("id", "")
    if app_id != module_dir.name:
        validation.error(f"{app_id or module_dir.name}: el id no coincide con la carpeta")
    if not APP_ID_RE.fullmatch(str(app_id)):
        validation.error(f"{module_dir.name}: identificador no válido")

    if not compose_path.exists():
        validation.error(f"{app_id}: falta compose.yaml")
        return manifest
    if not readme_path.exists():
        validation.error(f"{app_id}: falta README.md")
    elif not readme_path.read_text(encoding="utf-8").strip():
        validation.error(f"{app_id}: README.md está vacío")

    for kind in ("required", "optional"):
        for dependency in manifest.get("dependencies", {}).get(kind, []):
            if dependency not in all_ids:
                validation.error(f"{app_id}: dependencia inexistente {dependency}")
            if dependency == app_id:
                validation.error(f"{app_id}: no puede depender de sí misma")

    for name, relative in manifest.get("hooks", {}).items():
        path = module_dir / relative
        if not path.exists():
            validation.error(f"{app_id}: hook {name} no existe: {relative}")
            continue
        if path.is_symlink():
            validation.error(f"{app_id}: los hooks no pueden ser enlaces simbólicos: {relative}")
        if not path.stat().st_mode & stat.S_IXUSR:
            validation.error(f"{app_id}: hook no ejecutable: {relative}")
        try:
            path.resolve().relative_to(module_dir.resolve())
        except ValueError:
            validation.error(f"{app_id}: hook fuera del módulo: {relative}")

    if manifest.get("backup", {}).get("supported") and "backup" not in manifest.get("hooks", {}):
        validation.error(f"{app_id}: declara backup pero no tiene hook backup")
    if manifest.get("restore", {}).get("supported") and "restore" not in manifest.get("hooks", {}):
        validation.error(f"{app_id}: declara restauración pero no tiene hook restore")
    if manifest.get("health", {}).get("strategy") == "hook" and "healthcheck" not in manifest.get("hooks", {}):
        validation.error(f"{app_id}: health.strategy=hook requiere hook healthcheck")

    storage_ids: set[str] = set()
    storage_envs: set[str] = set()
    for item in manifest.get("storage", []):
        sid = item.get("id", "")
        env = item.get("env", "")
        if sid in storage_ids:
            validation.error(f"{app_id}: almacenamiento duplicado: {sid}")
        if env in storage_envs:
            validation.error(f"{app_id}: variable de almacenamiento duplicada: {env}")
        storage_ids.add(sid)
        storage_envs.add(env)
        if item.get("preferred") == "nas" and not item.get("nas"):
            validation.error(f"{app_id}/{sid}: preferencia NAS sin ruta NAS")
        if item.get("preferred") == "nas" and not item.get("network_allowed"):
            validation.error(f"{app_id}/{sid}: se propone NAS, pero network_allowed=false")
        if item.get("class") == "database" and item.get("preferred") != "local":
            validation.error(f"{app_id}/{sid}: una base de datos debe preferir almacenamiento local")
        if item.get("class") == "database" and item.get("network_allowed"):
            validation.error(f"{app_id}/{sid}: una base de datos no debe permitir almacenamiento de red")
        try:
            mode = int(str(item.get("fallback_mode", "0")), 8)
            if mode & 0o002:
                validation.error(f"{app_id}/{sid}: fallback_mode no puede permitir escritura global")
        except ValueError:
            validation.error(f"{app_id}/{sid}: fallback_mode no es octal")

    try:
        compose_raw = compose_path.read_text(encoding="utf-8")
        compose = yaml.safe_load(compose_raw)
    except Exception as exc:
        validation.error(f"{app_id}/compose.yaml: YAML inválido: {exc}")
        return manifest
    if not isinstance(compose, dict) or not isinstance(compose.get("services"), dict):
        validation.error(f"{app_id}/compose.yaml: falta services")
        return manifest
    if compose.get("name") != app_id:
        validation.error(f"{app_id}/compose.yaml: name debe ser {app_id}")

    required_vars = set(VAR_RE.findall(compose_raw))
    configure = hook_path(module_dir, manifest, "configure")
    configure_text = configure.read_text(encoding="utf-8") if configure and configure.exists() else ""
    for storage_env in storage_envs:
        required_vars.discard(storage_env)
        required_vars.discard(f"STORAGE_{storage_env}")
    missing_vars = sorted(
        var
        for var in required_vars
        if f"{var}=" not in configure_text
        and var not in {"TZ", "PROXY_NETWORK", "PROXY_NETWORK_NAME", "APP_VERSION"}
        and not RESOURCE_VAR_RE.fullmatch(var)
    )
    if missing_vars and manifest.get("status") == "active":
        validation.error(f"{app_id}: configure.sh no genera variables requeridas: {missing_vars}")

    version_env = versions.get("version_env", "")
    if version_env and f"{version_env}=" not in configure_text and manifest.get("status") == "active":
        validation.error(f"{app_id}: configure.sh no genera {version_env}")

    versioned_images = [entry for entry in versions.get("images", []) if entry.get("versioned")]
    for entry in versions.get("images", []):
        has_placeholder = "{version}" in entry.get("reference", "")
        if has_placeholder != bool(entry.get("versioned")):
            validation.error(f"{app_id}: inconsistencia versioned en imagen {entry.get('name')}")
    if not versioned_images and versions.get("provider", {}).get("type") != "static":
        validation.warning(f"{app_id}: proveedor dinámico sin imágenes versionadas")

    security = manifest.get("security", {})
    declared_caps = set(security.get("capabilities", []))
    observed_caps: set[str] = set()
    for feature in security.get("optional_features", []):
        if f"hook_feature_enabled {feature}" not in configure_text:
            validation.error(f"{app_id}: la función opcional {feature} no está implementada por configure.sh")

    for service_name, service in compose["services"].items():
        if not isinstance(service, dict):
            validation.error(f"{app_id}/{service_name}: servicio inválido")
            continue
        if manifest.get("status") == "active":
            if service.get("init") is not True:
                validation.error(f"{app_id}/{service_name}: debe activar init:true")
            security_opts = service.get("security_opt", []) or []
            if security.get("no_new_privileges") and "no-new-privileges:true" not in security_opts:
                validation.error(f"{app_id}/{service_name}: falta no-new-privileges:true")
            if "mem_limit" not in service:
                validation.error(f"{app_id}/{service_name}: falta mem_limit")
            if "pids_limit" not in service:
                validation.error(f"{app_id}/{service_name}: falta pids_limit")
        if service.get("privileged") is True and security.get("privileged") != "required":
            validation.error(f"{app_id}/{service_name}: privileged:true no está permitido en el Compose base")
        for capability in service.get("cap_add", []) or []:
            observed_caps.add(str(capability))
        if app_id != "nginx-proxy-manager" and service.get("ports"):
            validation.error(f"{app_id}/{service_name}: no debe publicar ports directamente")
        for volume in service.get("volumes", []) or []:
            if isinstance(volume, dict) and volume.get("type") == "bind":
                bind = volume.get("bind", {})
                if bind.get("create_host_path") is not False:
                    validation.error(f"{app_id}/{service_name}: bind sin create_host_path:false")
        image = service.get("image")
        if image and not isinstance(image, str):
            validation.error(f"{app_id}/{service_name}: image debe ser texto")
        if isinstance(image, str) and re.search(r"(?::|/)latest(?:@|$)", image):
            validation.error(f"{app_id}/{service_name}: no se admite la etiqueta latest")
        if service.get("restart") not in {"unless-stopped", "no", None}:
            validation.warning(f"{app_id}/{service_name}: política restart no estándar: {service.get('restart')}")

    undeclared_caps = observed_caps - declared_caps
    if undeclared_caps:
        validation.error(f"{app_id}: capacidades no declaradas en security.capabilities: {sorted(undeclared_caps)}")

    networks = compose.get("networks", {}) or {}
    for service_name in ("database", "redis"):
        service = compose["services"].get(service_name)
        if not isinstance(service, dict) or service.get("network_mode") == "host":
            continue
        attached = service.get("networks", []) or []
        names = list(attached) if isinstance(attached, (list, dict)) else []
        for network_name in names:
            definition = networks.get(network_name, {})
            if not isinstance(definition, dict) or definition.get("internal") is not True:
                validation.error(f"{app_id}/{service_name}: la red {network_name} debe ser internal:true")

    if app_id == "nginx-proxy-manager" and "NPM_ADMIN_BIND_IP:-0.0.0.0" in compose_raw:
        validation.error("nginx-proxy-manager: el panel administrativo no puede escuchar por defecto en 0.0.0.0")

    has_host_network = any(
        isinstance(service, dict) and service.get("network_mode") == "host"
        for service in compose["services"].values()
    )
    if bool(manifest.get("capabilities", {}).get("host_network")) != has_host_network:
        validation.error(f"{app_id}: capabilities.host_network no coincide con compose.yaml")

    capabilities = manifest.get("capabilities", {})
    if capabilities.get("proxy") != bool(manifest.get("proxy", {}).get("enabled")):
        validation.error(f"{app_id}: capabilities.proxy no coincide con proxy.enabled")
    if capabilities.get("backup") != bool(manifest.get("backup", {}).get("supported")):
        validation.error(f"{app_id}: capabilities.backup no coincide con backup.supported")
    if capabilities.get("restore") != bool(manifest.get("restore", {}).get("supported")):
        validation.error(f"{app_id}: capabilities.restore no coincide con restore.supported")

    return manifest


def check_dependency_cycles(apps: dict[str, dict[str, Any]], validation: Validation) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(app_id: str, chain: list[str]) -> None:
        if app_id in visiting:
            validation.error("ciclo de dependencias: " + " -> ".join(chain + [app_id]))
            return
        if app_id in visited:
            return
        visiting.add(app_id)
        for dep in apps.get(app_id, {}).get("dependencies", {}).get("required", []):
            if dep in apps:
                visit(dep, chain + [app_id])
        visiting.remove(app_id)
        visited.add(app_id)

    for app_id in apps:
        visit(app_id, [])


def validate_repository(only_app: str | None = None) -> None:
    validation = Validation()
    module_dirs = sorted(path for path in (ROOT / "apps").iterdir() if (path / "app.json").exists())
    all_ids = {path.name for path in module_dirs}
    if only_app:
        module_dirs = [path for path in module_dirs if path.name == only_app]
        if not module_dirs:
            validation.error(f"No existe el módulo {only_app}")
            validation.finish()
    apps: dict[str, dict[str, Any]] = {}
    for module_dir in module_dirs:
        manifest = validate_module(module_dir, all_ids, validation)
        if manifest:
            apps[manifest.get("id", module_dir.name)] = manifest
    if not only_app:
        check_dependency_cycles(apps, validation)
        defaults = ROOT / "config/defaults.json"
        if defaults.exists():
            data = load_json(defaults, validation)
            if data and data.get("schema_version") not in (1, 2, 3, 4):
                validation.error("config/defaults.json: schema_version no compatible")
        example = ROOT / "examples/homelab.example.json"
        if example.exists():
            data = load_json(example, validation)
            if data:
                validate_schema(data, CONFIG_SCHEMA, example, validation)
        plan_example = ROOT / "examples/plan.example.json"
        if plan_example.exists():
            data = load_json(plan_example, validation)
            if data:
                validate_schema(data, PLAN_SCHEMA, plan_example, validation)
        for schema_path in sorted((ROOT / "schemas").glob("*.json")):
            load_json(schema_path, validation)
    validation.finish()
    active = sum(1 for app in apps.values() if app.get("status") == "active")
    drafts = sum(1 for app in apps.values() if app.get("status") == "draft")
    print(f"Catálogo válido: {active} aplicaciones activas, {drafts} borradores")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", help="validar únicamente un módulo")
    args = parser.parse_args()
    validate_repository(args.app)


if __name__ == "__main__":
    main()
