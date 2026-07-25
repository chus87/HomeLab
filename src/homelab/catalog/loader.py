from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from ..errors import ValidationError
from ..models import ApplicationModule, ImageDefinition, ProxyDefinition, StorageResource, VersionManifest

APP_ID_RE = re.compile(r"^[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?$")
RUNTIME_FILES = ("app.json", "versions.json", "compose.yaml", "nginx-advanced.conf")
RUNTIME_DIRS = ("hooks", "migrations")


def _load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"JSON inválido en {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"{path} debe contener un objeto JSON")
    return data


def module_checksum(module_dir: Path) -> str:
    digest = hashlib.sha256()
    paths: list[Path] = []
    for name in RUNTIME_FILES:
        path = module_dir / name
        if path.is_file():
            paths.append(path)
    for directory in RUNTIME_DIRS:
        root = module_dir / directory
        if root.is_dir():
            paths.extend(path for path in root.rglob("*") if path.is_file())
    for path in sorted(paths):
        relative = path.relative_to(module_dir).as_posix().encode()
        digest.update(relative)
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
        digest.update(b"\0")
    return digest.hexdigest()


def _storage(manifest: dict[str, Any], app_id: str) -> tuple[StorageResource, ...]:
    resources: list[StorageResource] = []
    seen: set[str] = set()
    for item in manifest.get("storage", []):
        if not isinstance(item, dict):
            raise ValidationError(f"{app_id}: storage debe contener objetos")
        resource_id = str(item.get("id", ""))
        if not APP_ID_RE.fullmatch(resource_id) or resource_id in seen:
            raise ValidationError(f"{app_id}: recurso de almacenamiento inválido o duplicado: {resource_id}")
        seen.add(resource_id)
        local = str(item.get("local", ""))
        nas = str(item.get("nas", ""))
        for value, label in ((local, "local"), (nas, "nas")):
            if value.startswith("/") or ".." in Path(value).parts:
                raise ValidationError(f"{app_id}/{resource_id}: ruta {label} insegura")
        resource_class = str(item.get("class", "data"))
        network_allowed = bool(item.get("network_allowed", False))
        if resource_class == "database" and network_allowed:
            raise ValidationError(f"{app_id}/{resource_id}: una base de datos no puede permitir NAS")
        write_ids: list[tuple[int, int]] = []
        for identity in item.get("write_ids", []):
            uid = int(identity.get("uid", -1))
            gid = int(identity.get("gid", -1))
            if not 0 <= uid <= 2**31 - 1 or not 0 <= gid <= 2**31 - 1:
                raise ValidationError(f"{app_id}/{resource_id}: UID/GID no válido")
            write_ids.append((uid, gid))
        fallback_raw = str(item.get("fallback_mode", "0750"))
        try:
            fallback_mode = int(fallback_raw, 8)
        except ValueError as exc:
            raise ValidationError(f"{app_id}/{resource_id}: fallback_mode no válido") from exc
        resources.append(
            StorageResource(
                id=resource_id,
                env=str(item.get("env", "")),
                resource_class=resource_class,
                preferred=str(item.get("preferred", "local")),
                local=local,
                nas=nas,
                network_allowed=network_allowed,
                write_ids=tuple(write_ids),
                fallback_mode=fallback_mode,
            )
        )
    return tuple(resources)


def _versions(data: dict[str, Any], app_id: str) -> VersionManifest:
    if data.get("schema_version") != 1:
        raise ValidationError(f"{app_id}: versions.json usa un esquema no compatible")
    provider = data.get("provider", {})
    normalization = data.get("normalization", {})
    compatibility = data.get("compatibility", {})
    images: list[ImageDefinition] = []
    for item in data.get("images", []):
        reference = str(item.get("reference", ""))
        versioned = bool(item.get("versioned", False))
        if not reference:
            raise ValidationError(f"{app_id}: imagen sin referencia")
        if versioned and "{version}" not in reference:
            raise ValidationError(f"{app_id}: imagen versionada sin {{version}}: {reference}")
        if not versioned and reference.endswith(":latest"):
            raise ValidationError(f"{app_id}: no se permite latest en módulos activos")
        images.append(ImageDefinition(str(item.get("name", "image")), reference, versioned))
    return VersionManifest(
        recommended=str(data.get("recommended", "")),
        provider_type=str(provider.get("type", "static")),
        repository=str(provider.get("repository", "")),
        channel=str(provider.get("channel", "stable")),
        include_prereleases=bool(provider.get("include_prereleases", False)),
        strip_prefix=str(normalization.get("strip_prefix", "")),
        append_suffix=str(normalization.get("append_suffix", "")),
        latest_requires_confirmation=bool(data.get("latest_requires_confirmation", True)),
        version_env=str(data.get("version_env", "APP_VERSION")),
        images=tuple(images),
        minimum_supported=str(compatibility.get("minimum_supported", "")),
        maximum_supported=str(compatibility.get("maximum_supported", "")),
        notes=tuple(str(item) for item in compatibility.get("notes", [])),
    )


def load_module(module_dir: Path) -> ApplicationModule:
    manifest_path = module_dir / "app.json"
    versions_path = module_dir / "versions.json"
    compose_path = module_dir / "compose.yaml"
    for required in (manifest_path, versions_path, compose_path, module_dir / "README.md"):
        if not required.is_file():
            raise ValidationError(f"Módulo incompleto: falta {required}")
    manifest = _load_json(manifest_path)
    versions_data = _load_json(versions_path)
    app_id = str(manifest.get("id", module_dir.name))
    if app_id != module_dir.name or not APP_ID_RE.fullmatch(app_id):
        raise ValidationError(f"El ID {app_id!r} no coincide con la carpeta {module_dir.name}")
    if manifest.get("schema_version") != 2:
        raise ValidationError(f"{app_id}: schema_version de módulo no compatible")
    dependencies = manifest.get("dependencies", {})
    capabilities = manifest.get("capabilities", {})
    security = manifest.get("security", {})
    if not isinstance(security, dict):
        raise ValidationError(f"{app_id}: security debe ser un objeto")
    if security.get("privileged") not in {"never", "optional", "required"}:
        raise ValidationError(f"{app_id}: security.privileged no válido")
    optional_features = security.get("optional_features", [])
    if not isinstance(optional_features, list) or len(optional_features) != len(set(optional_features)):
        raise ValidationError(f"{app_id}: security.optional_features no válido")
    proxy_data = manifest.get("proxy", {})
    proxy = ProxyDefinition(
        enabled=bool(proxy_data.get("enabled", False)),
        host=str(proxy_data.get("host", "")),
        port=int(proxy_data.get("port", 0) or 0),
        scheme=str(proxy_data.get("scheme", "http")),
        websocket=bool(proxy_data.get("websocket", False)),
        default_access=str(proxy_data.get("default_access", "none")),
    )
    if bool(capabilities.get("proxy")) != proxy.enabled:
        raise ValidationError(f"{app_id}: capabilities.proxy no coincide con proxy.enabled")
    hook_paths: dict[str, Path] = {}
    allowed_hooks = {
        "configure", "pre_install", "post_install", "pre_upgrade", "post_upgrade",
        "pre_apply", "post_apply", "post_domain", "healthcheck", "backup", "verify_backup",
        "restore", "pre_remove", "post_remove",
    }
    for name, relative in manifest.get("hooks", {}).items():
        if name not in allowed_hooks:
            raise ValidationError(f"{app_id}: hook desconocido {name}")
        path = module_dir / str(relative)
        if not path.is_file():
            raise ValidationError(f"{app_id}: falta el hook {path}")
        if not path.stat().st_mode & 0o111:
            raise ValidationError(f"{app_id}: el hook no es ejecutable: {path}")
        hook_paths[name] = path
    if "configure" not in hook_paths:
        raise ValidationError(f"{app_id}: configure es obligatorio")
    if bool(manifest.get("backup", {}).get("supported")) and "backup" not in hook_paths:
        raise ValidationError(f"{app_id}: declara backup pero no tiene hook")
    if bool(manifest.get("restore", {}).get("supported")) and "restore" not in hook_paths:
        raise ValidationError(f"{app_id}: declara restore pero no tiene hook")
    dns_data = manifest.get("dns", {})
    return ApplicationModule(
        id=app_id,
        name=str(manifest.get("name", app_id)),
        description=str(manifest.get("description", "")),
        category=str(manifest.get("category", "other")),
        status=str(manifest.get("status", "draft")),
        homepage=str(manifest.get("homepage", "")),
        order=int(manifest.get("order", 9999)),
        required_dependencies=tuple(str(item) for item in dependencies.get("required", [])),
        optional_dependencies=tuple(str(item) for item in dependencies.get("optional", [])),
        capabilities={str(key): bool(value) for key, value in capabilities.items()},
        security=dict(security),
        storage=_storage(manifest, app_id),
        host_ports=tuple(manifest.get("host_ports", [])),
        proxy=proxy,
        dns_prefix=str(dns_data.get("suggested_prefix", app_id)),
        backup=dict(manifest.get("backup", {})),
        restore=dict(manifest.get("restore", {})),
        health=dict(manifest.get("health", {})),
        access=dict(manifest.get("access", {"protocol": "http", "direct_port": None})),
        credentials=dict(manifest.get("credentials", {"mode": "none", "fields": [], "onboarding_note": ""})),
        hooks=hook_paths,
        versions=_versions(versions_data, app_id),
        module_dir=module_dir,
        compose_file=compose_path,
        checksum=module_checksum(module_dir),
        raw=manifest,
    )


class Catalog:
    def __init__(self, apps_dir: Path) -> None:
        self.apps_dir = apps_dir
        self.modules: dict[str, ApplicationModule] = {}

    def load(self) -> "Catalog":
        modules: dict[str, ApplicationModule] = {}
        for path in sorted(self.apps_dir.glob("*/app.json")):
            module = load_module(path.parent)
            if module.id in modules:
                raise ValidationError(f"Módulo duplicado: {module.id}")
            modules[module.id] = module
        self.modules = modules
        self.validate_dependencies()
        return self

    def validate_dependencies(self) -> None:
        for app in self.modules.values():
            for dependency in app.required_dependencies + app.optional_dependencies:
                if dependency not in self.modules:
                    raise ValidationError(f"{app.id} depende de un módulo inexistente: {dependency}")
        self.topological_order(self.modules)

    def active(self) -> dict[str, ApplicationModule]:
        return {key: value for key, value in self.modules.items() if value.status == "active"}

    def get(self, app_id: str) -> ApplicationModule:
        try:
            return self.modules[app_id]
        except KeyError as exc:
            raise ValidationError(f"Aplicación desconocida: {app_id}") from exc

    def closure(self, selected: Iterable[str]) -> set[str]:
        result = set(selected)
        pending = list(result)
        while pending:
            app_id = pending.pop()
            module = self.get(app_id)
            for dependency in module.required_dependencies:
                if dependency not in result:
                    result.add(dependency)
                    pending.append(dependency)
        return result

    def topological_order(self, selected: Iterable[str]) -> list[str]:
        closure = self.closure(selected)
        indegree = {app_id: 0 for app_id in closure}
        edges: dict[str, set[str]] = defaultdict(set)
        for app_id in closure:
            for dependency in self.get(app_id).required_dependencies:
                if dependency in closure and app_id not in edges[dependency]:
                    edges[dependency].add(app_id)
                    indegree[app_id] += 1

        def key(app_id: str) -> tuple[int, str, str]:
            app = self.get(app_id)
            return app.order, app.name.lower(), app.id

        ready = sorted((item for item, degree in indegree.items() if degree == 0), key=key)
        result: list[str] = []
        while ready:
            app_id = ready.pop(0)
            result.append(app_id)
            for child in sorted(edges.get(app_id, ()), key=key):
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
                    ready.sort(key=key)
        if len(result) != len(closure):
            cycle = ", ".join(sorted(item for item, degree in indegree.items() if degree > 0))
            raise ValidationError(f"Ciclo de dependencias: {cycle}")
        return result
