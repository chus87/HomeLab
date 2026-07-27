from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import cast

from ..errors import ValidationError
from ..types import JsonObject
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

_BLOCKED_SERVICE_FIELDS: dict[str, tuple[str, str]] = {
    "secrets": ("SERVICE_SECRETS", "referencia secretos externos"),
    "configs": ("SERVICE_CONFIGS", "referencia configuraciones externas"),
    "volumes_from": ("VOLUMES_FROM", "hereda todos los montajes de otro contenedor"),
    "external_links": ("EXTERNAL_LINKS", "se conecta a contenedores externos al proyecto"),
    "provider": ("EXTERNAL_PROVIDER", "delega su ejecución en un proveedor externo"),
    "develop": ("DEVELOP_WATCH", "puede sincronizar archivos del equipo durante el desarrollo"),
    "credential_spec": ("CREDENTIAL_SPEC", "solicita credenciales específicas del host"),
    "cgroup_parent": ("CGROUP_PARENT", "modifica su ubicación dentro de los grupos de control del host"),
    "isolation": ("CUSTOM_ISOLATION", "solicita un modo de aislamiento específico de la plataforma"),
    "runtime": ("CUSTOM_RUNTIME", "solicita un runtime de contenedores distinto del predeterminado"),
    "device_cgroup_rules": ("DEVICE_CGROUP_RULES", "modifica las reglas de acceso a dispositivos"),
    "gpus": ("GPU_ACCESS", "solicita acceso directo a GPU"),
}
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
                return PortCandidate(service, int(parts[0]), None, cast(str, protocol))
            return PortCandidate(service, int(parts[-1]), int(parts[-2]), cast(str, protocol))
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
    return PortCandidate(service, target, published, cast(str, protocol))


def _mount_parts(value: object, service: str) -> tuple[str, str, str, bool]:
    if isinstance(value, str):
        parts = value.split(":")
        if len(parts) == 1:
            return "volume", "", parts[0], False
        source, target = parts[0], parts[1]
        options = parts[2].split(",") if len(parts) > 2 else []
        kind = "bind" if source.startswith(('.', '/')) or "${" in source else "volume"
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
    if name.endswith(("_USER", "_USERNAME")):
        return project_name.replace("-", "_")
    if name.endswith(("_DB", "_DATABASE", "_DB_NAME", "_DATABASE_NAME")):
        return project_name.replace("-", "_")
    return ""


def _variables(content: str, project_name: str) -> tuple[ComposeVariable, ...]:
    result: dict[str, ComposeVariable] = {}
    for match in _VAR_RE.finditer(content):
        name, operator, value = match.groups()
        operator = operator or ""
        default = value if operator in {":-", "-"} else ""
        required = operator in {":?", "?"} or not operator
        current = result.get(name)
        candidate = ComposeVariable(
            name=name,
            default=default,
            required=required,
            secret=bool(_SECRET_RE.search(name)),
            suggested=_suggest_variable(name, project_name),
        )
        if current is None or (candidate.required and not current.required):
            result[name] = candidate
    return tuple(result[name] for name in sorted(result))


def _blocked_host_source(source: str) -> bool:
    if source == "/var/run/docker.sock" or source == "/run/docker.sock":
        return True
    if not source.startswith("/"):
        return False
    return any(source == root or source.startswith(root + "/") for root in _BLOCKED_HOST_PATHS)



def _top_level_findings(compose: JsonObject) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    for field in ("include", "extends"):
        if field in compose:
            findings.append(ImportFinding(
                f"UNSUPPORTED_{field.upper()}", RiskLevel.BLOCKER,
                f"El Compose utiliza {field}",
                "Ese mecanismo puede leer otros archivos que no forman parte de la descarga revisada.",
                field=field,
            ))
    for field in ("secrets", "configs"):
        if field in compose:
            findings.append(ImportFinding(
                f"EXTERNAL_{field.upper()}", RiskLevel.BLOCKER,
                f"El Compose declara {field}",
                "Los archivos o valores asociados deben estudiarse por separado antes de importar la aplicación.",
                field=field,
            ))
    return findings


def _service_option_findings(service_name: str, service: dict[str, object], image: str) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    if not image:
        findings.append(ImportFinding(
            "SERVICE_WITHOUT_IMAGE", RiskLevel.BLOCKER,
            f"{service_name} no utiliza una imagen publicada",
            "Las construcciones locales no se ejecutan automáticamente porque pueden incluir código no revisado.",
            service=service_name,
            field="image",
        ))
    if "build" in service:
        findings.append(ImportFinding(
            "BUILD_CONTEXT", RiskLevel.BLOCKER,
            f"{service_name} necesita construir una imagen",
            "El contexto de construcción y su Dockerfile deben revisarse manualmente.",
            service=service_name,
            field="build",
        ))
    for field in ("env_file", "label_file"):
        if field in service:
            findings.append(ImportFinding(
                f"EXTERNAL_{field.upper()}", RiskLevel.BLOCKER,
                f"{service_name} referencia {field}",
                "El archivo referenciado no está incluido de forma verificable en el Compose descargado.",
                service=service_name,
                field=field,
            ))
    for field, (code, description) in _BLOCKED_SERVICE_FIELDS.items():
        if service.get(field) not in (None, False, "", [], {}):
            findings.append(ImportFinding(
                code, RiskLevel.BLOCKER,
                f"{service_name} {description}",
                "HomeLab no conserva automáticamente esta opción porque amplía el acceso al host o depende de recursos no revisados.",
                service=service_name,
                field=field,
            ))
    if bool(service.get("use_api_socket", False)):
        findings.append(ImportFinding(
            "ENGINE_API_ACCESS", RiskLevel.BLOCKER,
            f"{service_name} solicita acceso a la API del motor de contenedores",
            "Ese acceso permite administrar imágenes y contenedores y debe estudiarse manualmente.",
            service=service_name,
            field="use_api_socket",
        ))
    if bool(service.get("oom_kill_disable", False)):
        findings.append(ImportFinding(
            "OOM_KILL_DISABLED", RiskLevel.BLOCKER,
            f"{service_name} impide que el sistema lo detenga por falta de memoria",
            "Esta opción puede comprometer la estabilidad del servidor y no se importa automáticamente.",
            service=service_name,
            field="oom_kill_disable",
        ))
    for field in ("network_mode", "pid", "ipc", "userns_mode", "uts", "cgroup"):
        if service.get(field) not in (None, False, ""):
            findings.append(ImportFinding(
                f"UNSAFE_{field.upper()}", RiskLevel.BLOCKER,
                f"{service_name} personaliza el espacio aislado {field}",
                "HomeLab crea redes y espacios aislados propios; esta excepción necesita un estudio manual específico.",
                service=service_name,
                field=field,
            ))
    return findings


def _service_policy_findings(service_name: str, service: dict[str, object]) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    for field, (code, description) in _CONFIRM_SERVICE_FIELDS.items():
        if service.get(field) not in (None, False, "", [], {}):
            findings.append(ImportFinding(
                code, RiskLevel.WARNING,
                f"{service_name} {description}",
                "Se conservará únicamente después de una confirmación explícita.",
                service=service_name,
                field=field,
                requires_confirmation=True,
            ))
    for field, (code, description) in _STRIPPED_SERVICE_FIELDS.items():
        if service.get(field) not in (None, False, "", [], {}):
            findings.append(ImportFinding(
                code, RiskLevel.INFO,
                f"{service_name} {description}",
                "Se retirará del módulo generado para evitar comportamientos implícitos o dependencias externas.",
                service=service_name,
                field=field,
            ))
    return findings


def _service_security_findings(service_name: str, service: dict[str, object], image: str) -> list[ImportFinding]:
    findings: list[ImportFinding] = []
    if bool(service.get("privileged", False)):
        findings.append(ImportFinding(
            "PRIVILEGED_CONTAINER", RiskLevel.BLOCKER,
            f"{service_name} solicita modo privilegiado",
            "Un contenedor privilegiado puede afectar directamente al servidor.",
            service=service_name,
            field="privileged",
        ))
    if service.get("devices"):
        findings.append(ImportFinding(
            "DEVICE_ACCESS", RiskLevel.BLOCKER,
            f"{service_name} solicita dispositivos del servidor",
            "Los dispositivos deben estudiarse y autorizarse de forma individual.",
            service=service_name,
            field="devices",
        ))
    capabilities = tuple(
        str(item).upper()
        for item in _sequence(service.get("cap_add"), label=f"{service_name}.cap_add")
    )
    if capabilities:
        findings.append(ImportFinding(
            "ADDED_CAPABILITIES", RiskLevel.WARNING,
            f"{service_name} solicita capacidades adicionales",
            "Se conservarán únicamente después de una confirmación explícita: " + ", ".join(capabilities),
            service=service_name,
            field="cap_add",
            requires_confirmation=True,
        ))
    security_options = tuple(
        str(item)
        for item in _sequence(service.get("security_opt"), label=f"{service_name}.security_opt")
    )
    if any("unconfined" in item.lower() for item in security_options):
        findings.append(ImportFinding(
            "UNCONFINED_SECURITY", RiskLevel.BLOCKER,
            f"{service_name} desactiva un perfil de seguridad",
            "Los perfiles sin confinamiento no se importan automáticamente.",
            service=service_name,
            field="security_opt",
        ))
    custom_security = tuple(
        item for item in security_options
        if not item.lower().startswith("no-new-privileges") and "unconfined" not in item.lower()
    )
    if custom_security:
        findings.append(ImportFinding(
            "CUSTOM_SECURITY_OPTIONS", RiskLevel.WARNING,
            f"{service_name} personaliza sus perfiles de seguridad",
            "Se conservarán únicamente después de una confirmación explícita: " + ", ".join(custom_security),
            service=service_name,
            field="security_opt",
            requires_confirmation=True,
        ))
    if image and "@sha256:" not in image:
        findings.append(ImportFinding(
            "IMAGE_WITHOUT_DIGEST", RiskLevel.INFO,
            f"{service_name} fija una etiqueta, pero no un digest inmutable",
            "HomeLab conservará una versión concreta y su flujo normal podrá bloquear la imagen; revisa siempre el editor y la etiqueta.",
            service=service_name,
            field="image",
        ))
    return findings


def _service_ports(
    service_name: str,
    service: dict[str, object],
) -> tuple[list[PortCandidate], list[ImportFinding]]:
    ports: list[PortCandidate] = []
    findings: list[ImportFinding] = []
    for raw_port in _sequence(service.get("ports"), label=f"{service_name}.ports"):
        port = _parse_port(raw_port, service_name)
        ports.append(port)
        findings.append(ImportFinding(
            "PUBLISHED_PORT", RiskLevel.INFO,
            f"{service_name} publica el puerto {port.container_port}/{port.protocol}",
            "Se quitará la publicación directa salvo que la conserves expresamente.",
            service=service_name,
            field="ports",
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
        if kind not in {"bind", "volume", "tmpfs"}:
            findings.append(ImportFinding(
                "UNSUPPORTED_MOUNT", RiskLevel.BLOCKER,
                f"{service_name} utiliza un montaje {kind}",
                "Solo se transforman montajes bind, volúmenes y tmpfs.",
                service=service_name,
                field="volumes",
            ))
            continue
        if kind == "tmpfs" or (mount_source in _SAFE_HOST_BINDS and read_only):
            continue
        if "docker.sock" in mount_source or _blocked_host_source(mount_source):
            findings.append(ImportFinding(
                "UNSAFE_HOST_MOUNT", RiskLevel.BLOCKER,
                f"{service_name} monta una ruta sensible del servidor",
                f"La ruta {mount_source or target} no puede incorporarse automáticamente.",
                service=service_name,
                field="volumes",
            ))
            continue
        if mount_source.startswith("/"):
            findings.append(ImportFinding(
                "ABSOLUTE_HOST_MOUNT", RiskLevel.BLOCKER,
                f"{service_name} depende de una ruta absoluta",
                f"La ruta {mount_source} debe estudiarse antes de moverla a una ubicación gestionada.",
                service=service_name,
                field="volumes",
            ))
            continue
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
                "Se transformará en una carpeta visible y gestionada por HomeLab.",
                service=service_name,
                field="volumes",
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
                    f"El valor de {key} se sustituirá por un secreto generado y no se copiará al módulo.",
                    service=service_name,
                    field=f"environment.{key}",
                ))
    if "container_name" in service:
        findings.append(ImportFinding(
            "CONTAINER_NAME", RiskLevel.INFO,
            f"{service_name} fija el nombre del contenedor",
            "Se eliminará para evitar conflictos entre instalaciones.",
            service=service_name,
            field="container_name",
        ))
    if not service.get("healthcheck"):
        findings.append(ImportFinding(
            "NO_HEALTHCHECK", RiskLevel.WARNING,
            f"{service_name} no declara healthcheck",
            "HomeLab comprobará que el contenedor esté en ejecución, pero no podrá validar completamente el servicio.",
            service=service_name,
            field="healthcheck",
        ))
    return findings


def _deduplicate_ports(ports: list[PortCandidate]) -> tuple[PortCandidate, ...]:
    seen: dict[str, PortCandidate] = {}
    for port in ports:
        seen.setdefault(port.key(), port)
    return tuple(sorted(seen.values(), key=lambda item: (item.service, item.container_port, item.protocol)))


class ComposeAnalyzer:
    def analyze(self, source: SourceDocument, compose: JsonObject) -> ComposeAnalysis:
        project_name = _slug(str(compose.get("name", "")), "imported-app")
        findings = _top_level_findings(compose)
        raw_services = _mapping(compose.get("services"), label="services")
        services: list[ServiceSummary] = []
        ports: list[PortCandidate] = []
        storage: list[StorageCandidate] = []
        resource_ids: set[str] = set()

        for service_name, raw_service in raw_services.items():
            service = _mapping(raw_service, label=f"services.{service_name}")
            image = str(service.get("image", ""))
            role = _role(service_name, image)
            findings.extend(_service_option_findings(service_name, service, image))
            findings.extend(_service_policy_findings(service_name, service))
            findings.extend(_service_security_findings(service_name, service, image))
            service_ports, port_findings = _service_ports(service_name, service)
            service_storage, storage_findings = _service_storage(
                project_name, service_name, service, role, resource_ids,
            )
            ports.extend(service_ports)
            storage.extend(service_storage)
            findings.extend(port_findings)
            findings.extend(storage_findings)
            findings.extend(_service_metadata_findings(service_name, service))
            services.append(ServiceSummary(
                name=service_name,
                image=image,
                role=role,
                ports=tuple(service_ports),
                has_healthcheck=bool(service.get("healthcheck")),
            ))

        ordered_ports = _deduplicate_ports(ports)
        if not any(port.container_port in _COMMON_WEB_PORTS and port.protocol == "tcp" for port in ordered_ports):
            findings.append(ImportFinding(
                "NO_OBVIOUS_WEB_PORT", RiskLevel.WARNING,
                "No se ha identificado un puerto web evidente",
                "Podrás indicar manualmente el servicio y el puerto, o dejar la aplicación sin publicar.",
            ))
        return ComposeAnalysis(
            source=source,
            project_name=project_name,
            services=tuple(services),
            storage=tuple(storage),
            ports=ordered_ports,
            variables=_variables(source.content.decode("utf-8"), project_name),
            findings=tuple(findings),
            compose=compose,
        )
