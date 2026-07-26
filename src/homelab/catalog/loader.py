from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal, cast

from ..errors import ValidationError
from ..models import (
    AccessDefinition,
    ApplicationModule,
    BackupDefinition,
    CapabilitiesDefinition,
    CredentialFieldDefinition,
    CredentialsDefinition,
    HealthDefinition,
    HostPortDefinition,
    ImageDefinition,
    ProxyDefinition,
    RestoreDefinition,
    SecurityDefinition,
    StorageResource,
    VersionManifest,
)
from ..types import JsonObject, JsonValue

APP_ID_RE = re.compile(r"^[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?$")
RUNTIME_FILES = ("app.json", "versions.json", "compose.yaml", "nginx-advanced.conf")
RUNTIME_DIRS = ("hooks", "migrations")
_ALLOWED_HOOKS = {
    "configure",
    "pre_install",
    "post_install",
    "pre_upgrade",
    "post_upgrade",
    "pre_apply",
    "post_apply",
    "post_domain",
    "healthcheck",
    "backup",
    "verify_backup",
    "restore",
    "pre_remove",
    "post_remove",
}


def _load_json(path: Path) -> JsonObject:
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"JSON inválido en {path}: {exc}") from exc
    return _object(loaded, label=str(path))


def _object(value: object, *, label: str) -> JsonObject:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValidationError(f"{label} debe contener un objeto JSON")
    return cast(JsonObject, value)


def _objects(value: object, *, label: str) -> tuple[JsonObject, ...]:
    if not isinstance(value, list):
        raise ValidationError(f"{label} debe contener una lista")
    return tuple(_object(item, label=f"{label}[{index}]") for index, item in enumerate(value))


def _strings(value: object, *, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValidationError(f"{label} debe contener una lista de texto")
    return tuple(value)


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


def _write_ids(item: JsonObject, *, app_id: str, resource_id: str) -> tuple[tuple[int, int], ...]:
    result: list[tuple[int, int]] = []
    for identity in _objects(item.get("write_ids", []), label=f"{app_id}/{resource_id}.write_ids"):
        uid = identity.get("uid")
        gid = identity.get("gid")
        if (
            not isinstance(uid, int)
            or isinstance(uid, bool)
            or not isinstance(gid, int)
            or isinstance(gid, bool)
            or not 0 <= uid <= 2**31 - 1
            or not 0 <= gid <= 2**31 - 1
        ):
            raise ValidationError(f"{app_id}/{resource_id}: UID/GID no válido")
        result.append((uid, gid))
    return tuple(result)


def _fallback_mode(item: JsonObject, *, app_id: str, resource_id: str) -> int:
    fallback_raw = item.get("fallback_mode", "0750")
    if not isinstance(fallback_raw, str):
        raise ValidationError(f"{app_id}/{resource_id}: fallback_mode no válido")
    try:
        return int(fallback_raw, 8)
    except ValueError as exc:
        raise ValidationError(f"{app_id}/{resource_id}: fallback_mode no válido") from exc


def _storage(manifest: JsonObject, app_id: str) -> tuple[StorageResource, ...]:
    resources: list[StorageResource] = []
    seen: set[str] = set()
    for item in _objects(manifest.get("storage", []), label=f"{app_id}.storage"):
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
        network_allowed = item.get("network_allowed", False)
        if not isinstance(network_allowed, bool):
            raise ValidationError(f"{app_id}/{resource_id}: network_allowed debe ser booleano")
        if resource_class == "database" and network_allowed:
            raise ValidationError(f"{app_id}/{resource_id}: una base de datos no puede permitir NAS")
        preferred = str(item.get("preferred", "local"))
        if preferred not in {"local", "nas"}:
            raise ValidationError(f"{app_id}/{resource_id}: preferred no válido")
        resources.append(
            StorageResource(
                id=resource_id,
                env=str(item.get("env", "")),
                resource_class=resource_class,
                preferred=cast(Literal["local", "nas"], preferred),  # validado arriba; el cast preciso se resuelve por Mypy
                local=local,
                nas=nas,
                network_allowed=network_allowed,
                write_ids=_write_ids(item, app_id=app_id, resource_id=resource_id),
                fallback_mode=_fallback_mode(item, app_id=app_id, resource_id=resource_id),
            )
        )
    return tuple(resources)


def _versions(data: JsonObject, app_id: str) -> VersionManifest:
    if data.get("schema_version") != 1:
        raise ValidationError(f"{app_id}: versions.json usa un esquema no compatible")
    provider = _object(data.get("provider", {}), label=f"{app_id}.versions.provider")
    normalization = _object(data.get("normalization", {}), label=f"{app_id}.versions.normalization")
    compatibility = _object(data.get("compatibility", {}), label=f"{app_id}.versions.compatibility")
    images: list[ImageDefinition] = []
    for item in _objects(data.get("images", []), label=f"{app_id}.versions.images"):
        reference = str(item.get("reference", ""))
        versioned = item.get("versioned", False)
        if not isinstance(versioned, bool):
            raise ValidationError(f"{app_id}: images.versioned debe ser booleano")
        if not reference:
            raise ValidationError(f"{app_id}: imagen sin referencia")
        if versioned and "{version}" not in reference:
            raise ValidationError(f"{app_id}: imagen versionada sin {{version}}: {reference}")
        if not versioned and reference.endswith(":latest"):
            raise ValidationError(f"{app_id}: no se permite latest en módulos activos")
        images.append(ImageDefinition(str(item.get("name", "image")), reference, versioned))
    prereleases = provider.get("include_prereleases", False)
    confirmation = data.get("latest_requires_confirmation", True)
    if not isinstance(prereleases, bool) or not isinstance(confirmation, bool):
        raise ValidationError(f"{app_id}: flags de versiones inválidos")
    return VersionManifest(
        recommended=str(data.get("recommended", "")),
        provider_type=str(provider.get("type", "static")),
        repository=str(provider.get("repository", "")),
        channel=str(provider.get("channel", "stable")),
        include_prereleases=prereleases,
        strip_prefix=str(normalization.get("strip_prefix", "")),
        append_suffix=str(normalization.get("append_suffix", "")),
        latest_requires_confirmation=confirmation,
        version_env=str(data.get("version_env", "APP_VERSION")),
        images=tuple(images),
        minimum_supported=str(compatibility.get("minimum_supported", "")),
        maximum_supported=str(compatibility.get("maximum_supported", "")),
        notes=_strings(compatibility.get("notes", []), label=f"{app_id}.versions.compatibility.notes"),
    )


def _dependencies(manifest: JsonObject, app_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    data = _object(manifest.get("dependencies", {}), label=f"{app_id}.dependencies")
    required = _strings(data.get("required", []), label=f"{app_id}.dependencies.required")
    optional = _strings(data.get("optional", []), label=f"{app_id}.dependencies.optional")
    return required, optional


def _boolean(data: Mapping[str, JsonValue], key: str, *, label: str, default: bool = False) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValidationError(f"{label}.{key} debe ser booleano")
    return value


def _capabilities(manifest: JsonObject, app_id: str) -> CapabilitiesDefinition:
    data = _object(manifest.get("capabilities", {}), label=f"{app_id}.capabilities")
    known = {"proxy", "dns", "backup", "restore", "host_network"}
    unknown = set(data) - known
    if unknown:
        raise ValidationError(f"{app_id}: capabilities desconocidas: {', '.join(sorted(unknown))}")
    return CapabilitiesDefinition(
        proxy=_boolean(data, "proxy", label=f"{app_id}.capabilities"),
        dns=_boolean(data, "dns", label=f"{app_id}.capabilities"),
        backup=_boolean(data, "backup", label=f"{app_id}.capabilities"),
        restore=_boolean(data, "restore", label=f"{app_id}.capabilities"),
        host_network=_boolean(data, "host_network", label=f"{app_id}.capabilities"),
    )


def _security(manifest: JsonObject, app_id: str) -> SecurityDefinition:
    data = _object(manifest.get("security", {}), label=f"{app_id}.security")
    privileged = data.get("privileged", "never")
    if privileged not in {"never", "optional", "required"}:
        raise ValidationError(f"{app_id}: security.privileged no válido")
    optional_features = _strings(
        data.get("optional_features", []), label=f"{app_id}.security.optional_features"
    )
    if len(optional_features) != len(set(optional_features)):
        raise ValidationError(f"{app_id}: security.optional_features contiene duplicados")
    return SecurityDefinition(
        no_new_privileges=_boolean(
            data, "no_new_privileges", label=f"{app_id}.security", default=True
        ),
        privileged=cast(Literal["never", "optional", "required"], privileged),
        capabilities=_strings(
            data.get("capabilities", []), label=f"{app_id}.security.capabilities"
        ),
        optional_features=optional_features,
        notes=_strings(data.get("notes", []), label=f"{app_id}.security.notes"),
    )


def _host_ports(manifest: JsonObject, app_id: str) -> tuple[HostPortDefinition, ...]:
    result: list[HostPortDefinition] = []
    seen: set[tuple[str, int]] = set()
    for item in _objects(manifest.get("host_ports", []), label=f"{app_id}.host_ports"):
        protocol = item.get("protocol", "tcp")
        scope = item.get("scope", "lan")
        port = item.get("port")
        if protocol not in {"tcp", "udp"}:
            raise ValidationError(f"{app_id}: protocolo de puerto no válido")
        if scope not in {"lan", "public"}:
            raise ValidationError(f"{app_id}: ámbito de puerto no válido")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValidationError(f"{app_id}: puerto de host no válido")
        identity = (str(protocol), port)
        if identity in seen:
            raise ValidationError(f"{app_id}: puerto duplicado {protocol}/{port}")
        seen.add(identity)
        result.append(HostPortDefinition(
                cast(Literal["tcp", "udp"], protocol),
                port,
                cast(Literal["lan", "public"], scope),
            ))
    return tuple(result)


def _backup(manifest: JsonObject, app_id: str) -> BackupDefinition:
    data = _object(manifest.get("backup", {}), label=f"{app_id}.backup")
    consistency = data.get("consistency", "unknown")
    if consistency not in {"quiesced", "metadata-only", "unknown"}:
        raise ValidationError(f"{app_id}: backup.consistency no válido")
    return BackupDefinition(
        supported=_boolean(data, "supported", label=f"{app_id}.backup"),
        consistency=cast(Literal["quiesced", "metadata-only", "unknown"], consistency),
    )


def _restore(manifest: JsonObject, app_id: str) -> RestoreDefinition:
    data = _object(manifest.get("restore", {}), label=f"{app_id}.restore")
    documentation = data.get("documentation", "")
    if not isinstance(documentation, str):
        raise ValidationError(f"{app_id}: restore.documentation debe ser texto")
    return RestoreDefinition(
        supported=_boolean(data, "supported", label=f"{app_id}.restore"),
        documentation=documentation,
    )


def _health(manifest: JsonObject, app_id: str) -> HealthDefinition:
    data = _object(manifest.get("health", {}), label=f"{app_id}.health")
    strategy = data.get("strategy", "compose")
    timeout = data.get("timeout", 600)
    if strategy not in {"compose", "hook"}:
        raise ValidationError(f"{app_id}: health.strategy no válido")
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise ValidationError(f"{app_id}: health.timeout no válido")
    return HealthDefinition(cast(Literal["compose", "hook"], strategy), timeout)


def _access(manifest: JsonObject, app_id: str) -> AccessDefinition:
    data = _object(
        manifest.get("access", {"protocol": "http", "direct_port": None}),
        label=f"{app_id}.access",
    )
    protocol = data.get("protocol", "http")
    direct_port = data.get("direct_port")
    if not isinstance(protocol, str) or not protocol:
        raise ValidationError(f"{app_id}: access.protocol no válido")
    if direct_port is not None and (
        not isinstance(direct_port, int)
        or isinstance(direct_port, bool)
        or not 1 <= direct_port <= 65535
    ):
        raise ValidationError(f"{app_id}: access.direct_port no válido")
    return AccessDefinition(protocol, direct_port)


def _credentials(manifest: JsonObject, app_id: str) -> CredentialsDefinition:
    data = _object(
        manifest.get("credentials", {"mode": "none", "fields": [], "onboarding_note": ""}),
        label=f"{app_id}.credentials",
    )
    mode = data.get("mode", "none")
    note = data.get("onboarding_note", "")
    if mode not in {"onboarding", "generated", "none"}:
        raise ValidationError(f"{app_id}: credentials.mode no válido")
    if not isinstance(note, str):
        raise ValidationError(f"{app_id}: credentials.onboarding_note debe ser texto")
    fields: list[CredentialFieldDefinition] = []
    for index, item in enumerate(
        _objects(data.get("fields", []), label=f"{app_id}.credentials.fields")
    ):
        source = item.get("source", "literal")
        if source not in {"secret", "config", "literal"}:
            raise ValidationError(f"{app_id}: credentials.fields[{index}].source no válido")
        values: dict[str, str] = {}
        for key in ("label", "key", "default", "fallback_config"):
            value = item.get(key, "")
            if not isinstance(value, str):
                raise ValidationError(
                    f"{app_id}: credentials.fields[{index}].{key} debe ser texto"
                )
            values[key] = value
        if not values["key"]:
            raise ValidationError(f"{app_id}: credentials.fields[{index}].key está vacío")
        fields.append(
            CredentialFieldDefinition(
                label=values["label"] or "Dato",
                source=cast(Literal["secret", "config", "literal"], source),
                key=values["key"],
                default=values["default"],
                fallback_config=values["fallback_config"],
            )
        )
    return CredentialsDefinition(
        cast(Literal["onboarding", "generated", "none"], mode), note, tuple(fields)
    )


def _proxy(manifest: JsonObject, capabilities: CapabilitiesDefinition, app_id: str) -> ProxyDefinition:
    data = _object(manifest.get("proxy", {}), label=f"{app_id}.proxy")
    enabled = data.get("enabled", False)
    websocket = data.get("websocket", False)
    port = data.get("port", 0)
    default_access = str(data.get("default_access", "none"))
    if not isinstance(enabled, bool) or not isinstance(websocket, bool):
        raise ValidationError(f"{app_id}: flags de proxy inválidos")
    if not isinstance(port, int) or isinstance(port, bool) or port < 0 or port > 65535:
        raise ValidationError(f"{app_id}: puerto de proxy inválido")
    if default_access not in {"public", "lan", "none"}:
        raise ValidationError(f"{app_id}: proxy.default_access no válido")
    proxy = ProxyDefinition(
        enabled=enabled,
        host=str(data.get("host", "")),
        port=port,
        scheme=str(data.get("scheme", "http")),
        websocket=websocket,
        default_access=cast(Literal["public", "lan", "none"], default_access),
    )
    if capabilities.proxy != proxy.enabled:
        raise ValidationError(f"{app_id}: capabilities.proxy no coincide con proxy.enabled")
    return proxy


def _hooks(manifest: JsonObject, module_dir: Path, app_id: str) -> dict[str, Path]:
    data = _object(manifest.get("hooks", {}), label=f"{app_id}.hooks")
    hooks: dict[str, Path] = {}
    for name, relative in data.items():
        if name not in _ALLOWED_HOOKS:
            raise ValidationError(f"{app_id}: hook desconocido {name}")
        if not isinstance(relative, str):
            raise ValidationError(f"{app_id}: ruta de hook inválida para {name}")
        path = module_dir / relative
        if not path.is_file():
            raise ValidationError(f"{app_id}: falta el hook {path}")
        if not path.stat().st_mode & 0o111:
            raise ValidationError(f"{app_id}: el hook no es ejecutable: {path}")
        hooks[name] = path
    if "configure" not in hooks:
        raise ValidationError(f"{app_id}: configure es obligatorio")
    return hooks


def _validate_operation_hooks(manifest: JsonObject, hooks: Mapping[str, Path], app_id: str) -> None:
    backup = _object(manifest.get("backup", {}), label=f"{app_id}.backup")
    restore = _object(manifest.get("restore", {}), label=f"{app_id}.restore")
    if backup.get("supported") is True and "backup" not in hooks:
        raise ValidationError(f"{app_id}: declara backup pero no tiene hook")
    if restore.get("supported") is True and "restore" not in hooks:
        raise ValidationError(f"{app_id}: declara restore pero no tiene hook")


def _required_files(module_dir: Path) -> tuple[Path, Path, Path]:
    manifest = module_dir / "app.json"
    versions = module_dir / "versions.json"
    compose = module_dir / "compose.yaml"
    for required in (manifest, versions, compose, module_dir / "README.md"):
        if not required.is_file():
            raise ValidationError(f"Módulo incompleto: falta {required}")
    return manifest, versions, compose


def load_module(module_dir: Path) -> ApplicationModule:
    manifest_path, versions_path, compose_path = _required_files(module_dir)
    manifest = _load_json(manifest_path)
    versions_data = _load_json(versions_path)
    app_id = str(manifest.get("id", module_dir.name))
    if app_id != module_dir.name or not APP_ID_RE.fullmatch(app_id):
        raise ValidationError(f"El ID {app_id!r} no coincide con la carpeta {module_dir.name}")
    if manifest.get("schema_version") != 2:
        raise ValidationError(f"{app_id}: schema_version de módulo no compatible")

    required_dependencies, optional_dependencies = _dependencies(manifest, app_id)
    capabilities = _capabilities(manifest, app_id)
    security = _security(manifest, app_id)
    proxy = _proxy(manifest, capabilities, app_id)
    hooks = _hooks(manifest, module_dir, app_id)
    _validate_operation_hooks(manifest, hooks, app_id)
    dns = _object(manifest.get("dns", {}), label=f"{app_id}.dns")

    host_ports = _host_ports(manifest, app_id)
    backup = _backup(manifest, app_id)
    restore = _restore(manifest, app_id)
    health = _health(manifest, app_id)
    access = _access(manifest, app_id)
    credentials = _credentials(manifest, app_id)
    if capabilities.backup != backup.supported:
        raise ValidationError(f"{app_id}: capabilities.backup no coincide con backup.supported")
    if capabilities.restore != restore.supported:
        raise ValidationError(f"{app_id}: capabilities.restore no coincide con restore.supported")

    return ApplicationModule(
        id=app_id,
        name=str(manifest.get("name", app_id)),
        description=str(manifest.get("description", "")),
        category=str(manifest.get("category", "other")),
        status=str(manifest.get("status", "draft")),
        homepage=str(manifest.get("homepage", "")),
        order=int(manifest.get("order", 9999)),
        required_dependencies=required_dependencies,
        optional_dependencies=optional_dependencies,
        capabilities=capabilities,
        security=security,
        storage=_storage(manifest, app_id),
        host_ports=host_ports,
        proxy=proxy,
        dns_prefix=str(dns.get("suggested_prefix", app_id)),
        backup=backup,
        restore=restore,
        health=health,
        access=access,
        credentials=credentials,
        hooks=hooks,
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
