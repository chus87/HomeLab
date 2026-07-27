from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import cast

from ..errors import ValidationError
from ..types import JsonObject, JsonValue
from .associated_files import AssociatedFileKind, AssociatedFileReference
from .models import (
    ComposeAnalysis,
    ComposeVariable,
    ImportFinding,
    PortCandidate,
    RiskLevel,
    ServiceSummary,
    SourceDocument,
    StorageCandidate,
    StoragePreference,
)
from .rules import DecisionAction, RuleEngine, default_rule_engine
from .typed_compose import ComposeProjectSpec, EnvironmentFileReference, EnvironmentFileScope

_VAR_RE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?:(:?[-?+])(.*?))?\}")
_SECRET_RE = re.compile(r"(?:PASSWORD|PASSWD|TOKEN|SECRET|API_KEY|PRIVATE_KEY|ENCRYPTION_KEY)$")
_ID_RE = re.compile(r"[^a-z0-9]+")
_SAFE_HOST_BINDS = {"/etc/localtime", "/etc/timezone"}
_BLOCKED_HOST_PATHS = ("/", "/boot", "/dev", "/etc", "/proc", "/root", "/run", "/sys", "/usr", "/var/run")
_DATABASE_WORDS = ("postgres", "mysql", "mariadb", "mongo", "database", "db")
_CACHE_WORDS = ("redis", "valkey", "memcached", "cache")
_BULK_WORDS = ("photo", "video", "media", "upload", "library", "document", "files", "datafiles")
_CONFIG_WORDS = ("config", "settings")
_LOG_WORDS = ("log", "logs")
_COMMON_WEB_PORTS = {80, 443, 3000, 5000, 8000, 8080, 8090, 8096, 8123, 2283}

_CONFIRM_SERVICE_FIELDS: dict[str, tuple[str, str]] = {
    "sysctls": ("CUSTOM_SYSCTLS", "ajusta parámetros del kernel dentro del contenedor"),
    "group_add": ("ADDITIONAL_GROUPS", "añade grupos suplementarios que pueden afectar a permisos sobre el host"),
    "extra_hosts": ("CUSTOM_HOSTS", "añade nombres e IP manuales dentro del contenedor"),
    "dns": ("CUSTOM_DNS", "sustituye los servidores DNS del contenedor"),
    "dns_search": ("CUSTOM_DNS_SEARCH", "cambia los dominios de búsqueda DNS"),
    "mac_address": ("CUSTOM_MAC_ADDRESS", "fija manualmente una dirección de red"),
}
_STRIPPED_SERVICE_FIELDS: dict[str, tuple[str, str]] = {
    "labels": ("SERVICE_LABELS", "declara etiquetas que podrían activar integraciones externas"),
    "links": ("LEGACY_LINKS", "utiliza enlaces heredados entre contenedores"),
    "label_file": ("LABEL_FILE", "carga etiquetas desde un archivo externo"),
}


def _slug(value: str, fallback: str) -> str:
    result = _ID_RE.sub("-", value.strip().lower()).strip("-")
    return result or fallback


def _mapping(value: object, *, label: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValidationError(f"{label} debe ser un objeto")
    return cast(dict[str, object], value)


def _sequence(value: object, *, label: str) -> list[object]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"{label} debe ser una lista")
    return value


def _role(service_name: str, image: str) -> str:
    value = f"{service_name} {image}".lower()
    if any(word in value for word in _DATABASE_WORDS):
        return "database"
    if any(word in value for word in _CACHE_WORDS):
        return "cache"
    if any(word in value for word in ("worker", "celery", "sidekiq", "queue")):
        return "worker"
    if any(word in value for word in ("migrate", "migration", "init", "setup")):
        return "task"
    return "application"


def _parse_port(value: object, service: str) -> PortCandidate:
    if isinstance(value, int) and not isinstance(value, bool):
        return PortCandidate(service, value, None, "tcp")
    if isinstance(value, str):
        raw, _, protocol_raw = value.partition("/")
        protocol = protocol_raw or "tcp"
        if protocol not in {"tcp", "udp"}:
            raise ValidationError(f"{service}: protocolo de puerto no válido: {protocol}")
        parts = raw.rsplit(":", 2)
        try:
            if len(parts) == 1:
                return PortCandidate(service, int(parts[0]), None, "tcp" if protocol == "tcp" else "udp")
            return PortCandidate(service, int(parts[-1]), int(parts[-2]), "tcp" if protocol == "tcp" else "udp")
        except ValueError as exc:
            raise ValidationError(f"{service}: puerto no válido: {value}") from exc
    item = _mapping(value, label=f"{service}.ports")
    target = item.get("target")
    published = item.get("published")
    protocol = str(item.get("protocol", "tcp"))
    if not isinstance(target, int) or isinstance(target, bool) or protocol not in {"tcp", "udp"}:
        raise ValidationError(f"{service}: puerto largo no válido")
    if published is not None and (not isinstance(published, int) or isinstance(published, bool)):
        raise ValidationError(f"{service}: puerto publicado no válido")
    return PortCandidate(service, target, published, "tcp" if protocol == "tcp" else "udp")


def _mount_parts(value: object, service: str) -> tuple[str, str, str, bool]:
    if isinstance(value, str):
        parts = value.split(":")
        if len(parts) == 1:
            return "volume", "", parts[0], False
        source, target = parts[0], parts[1]
        options = parts[2].split(",") if len(parts) > 2 else []
        kind = "bind" if source.startswith((".", "/")) or "${" in source else "volume"
        return kind, source, target, "ro" in options
    item = _mapping(value, label=f"{service}.volumes")
    kind = str(item.get("type", "volume"))
    source = str(item.get("source", ""))
    target = str(item.get("target", ""))
    if not target:
        raise ValidationError(f"{service}: montaje sin ruta de destino")
    return kind, source, target, bool(item.get("read_only", False))


def _storage_class(role: str, target: str, source: str) -> tuple[str, StoragePreference, bool]:
    value = f"{target} {source}".lower()
    if role == "database" or any(word in value for word in _DATABASE_WORDS):
        return "database", StoragePreference.LOCAL, False
    if role == "cache" or any(word in value for word in _CACHE_WORDS):
        return "cache", StoragePreference.LOCAL, False
    if any(word in value for word in _BULK_WORDS):
        return "bulk", StoragePreference.NAS, True
    if any(word in value for word in _CONFIG_WORDS):
        return "config", StoragePreference.LOCAL, False
    if any(word in value for word in _LOG_WORDS):
        return "logs", StoragePreference.LOCAL, False
    return "application", StoragePreference.LOCAL, True


def _suggest_variable(name: str, project_name: str) -> str:
    if name == "TZ":
        return "Europe/Madrid"
    if name.endswith(("_USER", "_USERNAME", "_DB", "_DATABASE", "_DB_NAME", "_DATABASE_NAME")):
        return project_name.replace("-", "_")
    return ""


def _variables(content: str, project_name: str) -> tuple[ComposeVariable, ...]:
    result: dict[str, ComposeVariable] = {}
    for match in _VAR_RE.finditer(content):
        name, operator, value = match.groups()
        operator = operator or ""
        default = value if operator in {":-", "-"} else ""
        required = operator in {":?", "?"} or not operator
        candidate = ComposeVariable(
            name=name,
            default=default,
            required=required,
            secret=bool(_SECRET_RE.search(name)),
            suggested=_suggest_variable(name, project_name),
        )
        current = result.get(name)
        if current is None or (candidate.required and not current.required):
            result[name] = candidate
    return tuple(result[name] for name in sorted(result))


def _blocked_host_source(source: str) -> bool:
    if source in {"/var/run/docker.sock", "/run/docker.sock"}:
        return True
    if not source.startswith("/"):
        return False
    return any(source == root or source.startswith(root + "/") for root in _BLOCKED_HOST_PATHS)


def _decision_finding(
    code: str,
    title: str,
    explanation: str,
    *,
    service: str = "",
    field: str = "",
    actions: tuple[DecisionAction, ...],
    recommended: DecisionAction,
    fingerprint: str = "",
    value: JsonValue = None,
) -> ImportFinding:
    if not fingerprint:
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        fingerprint = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return ImportFinding(
        code=code,
        level=RiskLevel.WARNING,
        title=title,
        explanation=explanation,
        service=service,
        field=field,
        requires_confirmation=True,
        allowed_actions=actions,
        recommended_action=recommended,
        fingerprint=fingerprint,
    )


def _top_level_findings(compose: JsonObject) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    file_actions = (DecisionAction.PROVIDE_FILES, DecisionAction.REMOVE, DecisionAction.MANUAL, DecisionAction.CANCEL)
    for field in ("include", "extends", "secrets", "configs"):
        if field in compose:
            findings.append(_decision_finding(
                f"EXTERNAL_{field.upper()}",
                f"El Compose utiliza {field}",
                "Necesito revisar también los archivos asociados antes de continuar.",
                field=field,
                actions=file_actions,
                recommended=DecisionAction.PROVIDE_FILES,
                value=compose[field],
            ))
    return findings


def _engine_findings(service_name: str, service: dict[str, object], engine: RuleEngine) -> list[ImportFinding]:
    json_values = cast(dict[str, JsonValue], service)
    findings: list[ImportFinding] = []
    for result in engine.evaluate(service_name, json_values):
        findings.append(ImportFinding(
            code=result.code,
            level=RiskLevel.BLOCKER if result.fatal else RiskLevel.WARNING,
            title=f"{service_name}: {result.title}",
            explanation=result.explanation,
            service=service_name,
            field=result.context.field,
            requires_confirmation=not result.fatal,
            allowed_actions=result.actions,
            recommended_action=result.recommended,
            fingerprint=result.context.fingerprint,
        ))
    return findings


def _service_option_findings(service_name: str, service: dict[str, object], image: str) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    if not image and "build" not in service:
        findings.append(ImportFinding(
            "SERVICE_WITHOUT_IMAGE",
            RiskLevel.BLOCKER,
            f"{service_name} no indica imagen ni construcción",
            "No se puede saber qué contenedor debe iniciarse.",
            service=service_name,
            field="image",
        ))
    return findings


def _service_policy_findings(service_name: str, service: dict[str, object]) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    preserve_remove = (DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.CANCEL)
    for field, (code, description) in _CONFIRM_SERVICE_FIELDS.items():
        if service.get(field) not in (None, False, "", [], {}):
            findings.append(_decision_finding(
                code,
                f"{service_name} {description}",
                "Puedes conservarlo, eliminarlo o cancelar la importación.",
                service=service_name,
                field=field,
                actions=preserve_remove,
                recommended=DecisionAction.REMOVE,
                value=cast(JsonValue, service.get(field)),
            ))
    for field, (code, description) in _STRIPPED_SERVICE_FIELDS.items():
        if service.get(field) not in (None, False, "", [], {}):
            findings.append(_decision_finding(
                code,
                f"{service_name} {description}",
                "Puedes conservarlo si es necesario para la aplicación.",
                service=service_name,
                field=field,
                actions=preserve_remove,
                recommended=DecisionAction.REMOVE,
                value=cast(JsonValue, service.get(field)),
            ))
    return findings


def _service_security_findings(service_name: str, service: dict[str, object], image: str) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    capabilities = tuple(str(item).upper() for item in _sequence(service.get("cap_add"), label=f"{service_name}.cap_add"))
    if capabilities:
        findings.append(_decision_finding(
            "ADDED_CAPABILITIES",
            f"{service_name} solicita capacidades adicionales",
            "Capacidades solicitadas: " + ", ".join(capabilities),
            service=service_name,
            field="cap_add",
            actions=(DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.CANCEL),
            recommended=DecisionAction.REMOVE,
            value=list(capabilities),
        ))
    security_options = tuple(str(item) for item in _sequence(service.get("security_opt"), label=f"{service_name}.security_opt"))
    if security_options:
        findings.append(_decision_finding(
            "CUSTOM_SECURITY_OPTIONS",
            f"{service_name} personaliza sus perfiles de seguridad",
            "Opciones solicitadas: " + ", ".join(security_options),
            service=service_name,
            field="security_opt",
            actions=(DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.CANCEL),
            recommended=DecisionAction.REMOVE,
            value=list(security_options),
        ))
    if image and "@sha256:" not in image:
        findings.append(ImportFinding(
            "IMAGE_WITHOUT_DIGEST",
            RiskLevel.INFO,
            f"{service_name} fija una etiqueta, pero no un digest inmutable",
            "NidoOps conservará una versión concreta y podrá bloquearla después por digest.",
            service=service_name,
            field="image",
        ))
    return findings


def _service_ports(service_name: str, service: dict[str, object]) -> tuple[list[PortCandidate], list[ImportFinding]]:
    ports: list[PortCandidate] = []
    findings: list[ImportFinding] = []
    for raw_port in _sequence(service.get("ports"), label=f"{service_name}.ports"):
        port = _parse_port(raw_port, service_name)
        ports.append(port)
        findings.append(ImportFinding(
            "PUBLISHED_PORT", RiskLevel.INFO,
            f"{service_name} publica el puerto {port.container_port}/{port.protocol}",
            "Se quitará la publicación directa salvo que la conserves expresamente.",
            service=service_name, field="ports",
        ))
    known = {item.key() for item in ports}
    for raw_port in _sequence(service.get("expose"), label=f"{service_name}.expose"):
        port = _parse_port(raw_port, service_name)
        if port.key() not in known:
            ports.append(port)
            known.add(port.key())
    return ports, findings


def _next_resource_id(target: str, service_name: str, resource_ids: set[str]) -> str:
    base_id = _slug(PurePosixPath(target).name or service_name, "data")
    resource_id = base_id
    suffix = 2
    while resource_id in resource_ids:
        resource_id = f"{base_id}-{suffix}"
        suffix += 1
    resource_ids.add(resource_id)
    return resource_id


def _service_storage(
    project_name: str,
    service_name: str,
    service: dict[str, object],
    role: str,
    resource_ids: set[str],
) -> tuple[list[StorageCandidate], list[ImportFinding]]:
    storage: list[StorageCandidate] = []
    findings: list[ImportFinding] = []
    for raw_mount in _sequence(service.get("volumes"), label=f"{service_name}.volumes"):
        kind, mount_source, target, read_only = _mount_parts(raw_mount, service_name)
        if kind == "tmpfs" or (mount_source in _SAFE_HOST_BINDS and read_only):
            continue
        if kind not in {"bind", "volume"}:
            findings.append(_decision_finding(
                "UNSUPPORTED_MOUNT",
                f"{service_name} utiliza un montaje {kind}",
                "NidoOps no conoce todavía una transformación automática para este tipo de montaje.",
                service=service_name, field="volumes",
                actions=(DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.MANUAL, DecisionAction.CANCEL),
                recommended=DecisionAction.MANUAL,
                value=cast(JsonValue, raw_mount),
            ))
            continue
        if "docker.sock" in mount_source:
            findings.append(_decision_finding(
                "DOCKER_SOCKET_ACCESS",
                f"{service_name} solicita acceso al socket de Docker",
                "Este acceso permite controlar otros contenedores y equivale a un permiso muy elevado.",
                service=service_name, field="volumes",
                actions=(DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.MANUAL, DecisionAction.CANCEL),
                recommended=DecisionAction.REMOVE,
                value=mount_source,
            ))
            continue
        sensitive = _blocked_host_source(mount_source)
        absolute = mount_source.startswith("/")
        if sensitive or absolute:
            findings.append(_decision_finding(
                "UNSAFE_HOST_MOUNT" if sensitive else "ABSOLUTE_HOST_MOUNT",
                f"{service_name} utiliza una ruta del servidor",
                f"Ruta solicitada: {mount_source}. Puedes moverla a una ruta gestionada o conservarla bajo tu responsabilidad.",
                service=service_name, field="volumes",
                actions=(DecisionAction.REMAP, DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.CANCEL),
                recommended=DecisionAction.REMAP,
                value=mount_source,
            ))
        resource_class, recommended, network_allowed = _storage_class(role, target, mount_source)
        resource_id = _next_resource_id(target, service_name, resource_ids)
        env_name = f"{project_name.replace('-', '_').upper()}_{resource_id.replace('-', '_').upper()}_LOCATION"
        storage.append(StorageCandidate(
            resource_id=resource_id,
            service=service_name,
            source=mount_source,
            target=target,
            read_only=read_only,
            resource_class=resource_class,
            recommended=recommended,
            network_allowed=network_allowed,
            env_name=env_name,
        ))
        if kind == "volume":
            findings.append(ImportFinding(
                "NAMED_VOLUME", RiskLevel.INFO,
                f"{service_name} utiliza un volumen de Docker",
                "Se transformará en una carpeta visible y gestionada por NidoOps.",
                service=service_name, field="volumes",
            ))
    return storage, findings


def _service_metadata_findings(service_name: str, service: dict[str, object]) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    environment = service.get("environment")
    if isinstance(environment, dict):
        for key, value in environment.items():
            if _SECRET_RE.search(str(key)) and isinstance(value, str) and value and "${" not in value:
                findings.append(ImportFinding(
                    "LITERAL_SECRET", RiskLevel.WARNING,
                    f"{service_name} contiene un secreto escrito directamente",
                    f"El valor de {key} se sustituirá por una referencia y no se copiará al módulo.",
                    service=service_name, field=f"environment.{key}",
                ))
    if "container_name" in service:
        findings.append(ImportFinding(
            "CONTAINER_NAME", RiskLevel.INFO,
            f"{service_name} fija el nombre del contenedor",
            "Se eliminará para evitar conflictos entre instalaciones.",
            service=service_name, field="container_name",
        ))
    if not service.get("healthcheck"):
        findings.append(ImportFinding(
            "NO_HEALTHCHECK", RiskLevel.WARNING,
            f"{service_name} no declara healthcheck",
            "NidoOps comprobará que el contenedor esté en ejecución, pero no podrá validar completamente el servicio.",
            service=service_name, field="healthcheck",
        ))
    return findings



def _associated_files(project: ComposeProjectSpec) -> tuple[AssociatedFileReference, ...]:
    raw = project.to_mapping()
    result: list[AssociatedFileReference] = []
    include = raw.get("include")
    include_values = [include] if isinstance(include, str) else include if isinstance(include, list) else []
    for value in include_values:
        if isinstance(value, str):
            result.append(AssociatedFileReference(value, AssociatedFileKind.INCLUDE))
        elif isinstance(value, dict) and isinstance(value.get("path"), str):
            result.append(AssociatedFileReference(str(value["path"]), AssociatedFileKind.INCLUDE))
    for field, kind in (("configs", AssociatedFileKind.CONFIG), ("secrets", AssociatedFileKind.SECRET)):
        definitions = raw.get(field)
        if isinstance(definitions, dict):
            for definition in definitions.values():
                if isinstance(definition, dict) and isinstance(definition.get("file"), str):
                    result.append(AssociatedFileReference(str(definition["file"]), kind))
    for service in project.services:
        build = service.raw.get("build")
        if isinstance(build, str):
            result.append(AssociatedFileReference(build, AssociatedFileKind.BUILD, service.name))
        elif isinstance(build, dict):
            context = build.get("context", ".")
            if isinstance(context, str):
                result.append(AssociatedFileReference(context, AssociatedFileKind.BUILD, service.name))
        label_file = service.raw.get("label_file")
        values = [label_file] if isinstance(label_file, str) else label_file if isinstance(label_file, list) else []
        for value in values:
            if isinstance(value, str):
                result.append(AssociatedFileReference(value, AssociatedFileKind.LABEL, service.name))
        extends = service.raw.get("extends")
        if isinstance(extends, dict) and isinstance(extends.get("file"), str):
            result.append(AssociatedFileReference(str(extends["file"]), AssociatedFileKind.INCLUDE, service.name))
    deduplicated: dict[tuple[str, AssociatedFileKind, str], AssociatedFileReference] = {}
    for item in result:
        deduplicated[(item.path, item.kind, item.service)] = item
    return tuple(deduplicated.values())

def _deduplicate_ports(ports: list[PortCandidate]) -> tuple[PortCandidate, ...]:
    seen: dict[str, PortCandidate] = {}
    for port in ports:
        seen.setdefault(port.key(), port)
    return tuple(sorted(seen.values(), key=lambda item: (item.service, item.container_port, item.protocol)))


class ComposeAnalyzer:
    def __init__(self, rule_engine: RuleEngine | None = None) -> None:
        self.rule_engine = rule_engine or default_rule_engine()

    def analyze(self, source: SourceDocument, compose: JsonObject | ComposeProjectSpec) -> ComposeAnalysis:
        project = compose if isinstance(compose, ComposeProjectSpec) else ComposeProjectSpec.from_mapping(compose)
        raw_compose = project.to_mapping()
        project_name = _slug(project.name, "imported-app")
        findings = _top_level_findings(raw_compose)
        services: list[ServiceSummary] = []
        ports: list[PortCandidate] = []
        storage: list[StorageCandidate] = []
        resource_ids: set[str] = set()

        for service_spec in project.services:
            service_name = service_spec.name
            service = _mapping(service_spec.raw, label=f"services.{service_name}")
            image = service_spec.image
            role = _role(service_name, image)
            findings.extend(_service_option_findings(service_name, service, image))
            findings.extend(_engine_findings(service_name, service, self.rule_engine))
            findings.extend(_service_policy_findings(service_name, service))
            findings.extend(_service_security_findings(service_name, service, image))
            service_ports, port_findings = _service_ports(service_name, service)
            service_storage, storage_findings = _service_storage(project_name, service_name, service, role, resource_ids)
            ports.extend(service_ports)
            storage.extend(service_storage)
            findings.extend(port_findings)
            findings.extend(storage_findings)
            findings.extend(_service_metadata_findings(service_name, service))
            services.append(ServiceSummary(service_name, image, role, tuple(service_ports), bool(service.get("healthcheck"))))

        ordered_ports = _deduplicate_ports(ports)
        if not any(port.container_port in _COMMON_WEB_PORTS and port.protocol == "tcp" for port in ordered_ports):
            findings.append(ImportFinding(
                "NO_OBVIOUS_WEB_PORT", RiskLevel.WARNING,
                "No se ha identificado un puerto web evidente",
                "Podrás indicar manualmente el servicio y el puerto, o dejar la aplicación sin publicar.",
            ))
        variables = _variables(source.content.decode("utf-8"), project_name)
        environment_files = project.environment_files
        if variables and not any(item.scope is EnvironmentFileScope.PROJECT for item in environment_files):
            environment_files = (
                EnvironmentFileReference(".env", EnvironmentFileScope.PROJECT, required=False),
                *environment_files,
            )
        return ComposeAnalysis(
            source=source,
            project_name=project_name,
            services=tuple(services),
            storage=tuple(storage),
            ports=ordered_ports,
            variables=variables,
            findings=tuple(findings),
            compose=project,
            environment_files=environment_files,
            associated_files=_associated_files(project),
        )
