from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import cast

import yaml

from ..catalog import load_module
from ..errors import ValidationError
from ..types import JsonObject
from .models import AccessMode, ComposeAnalysis, ImportAnswers, ImportFinding, RiskLevel, StoragePreference

_SECRET_RE = re.compile(r"(?:PASSWORD|PASSWD|TOKEN|SECRET|API_KEY|PRIVATE_KEY|ENCRYPTION_KEY)$")
_VAR_RE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?:(:?[-?+])(.*?))?\}")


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


def _port_key(service: str, value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{service}:{value}/tcp"
    if isinstance(value, str):
        raw, _, protocol = value.partition("/")
        return f"{service}:{int(raw.rsplit(':', 1)[-1])}/{protocol or 'tcp'}"
    item = _mapping(value, label=f"{service}.ports")
    return f"{service}:{int(item['target'])}/{item.get('protocol', 'tcp')}"


def _mount_parts(value: object) -> tuple[str, str, str, bool]:
    if isinstance(value, str):
        parts = value.split(":")
        if len(parts) == 1:
            return "volume", "", parts[0], False
        source, target = parts[0], parts[1]
        options = parts[2].split(",") if len(parts) > 2 else []
        kind = "bind" if source.startswith(('.', '/')) or "${" in source else "volume"
        return kind, source, target, "ro" in options
    item = _mapping(value, label="volumes")
    return (
        str(item.get("type", "volume")),
        str(item.get("source", "")),
        str(item.get("target", "")),
        bool(item.get("read_only", False)),
    )


def _replace_variables(value: str, answers: ImportAnswers, *, secret_names: set[str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name, operator, raw = match.groups()
        if name in secret_names:
            return "${" + name + ":?Define " + name + "}"
        if name in answers.variables:
            return answers.variables[name]
        if operator in {":-", "-"}:
            return raw
        return match.group(0)
    return _VAR_RE.sub(replace, value)


def _image_with_tag(image: str, service: str, answers: ImportAnswers) -> str:
    resolved = _replace_variables(image, answers, secret_names=set())
    if "@" in resolved:
        return resolved
    slash = resolved.rfind("/")
    colon = resolved.rfind(":")
    tag = answers.image_tags.get(service)
    if colon <= slash:
        if not tag:
            raise ValidationError(f"{service}: falta una etiqueta de imagen")
        return f"{resolved}:{tag}"
    if resolved[colon + 1 :].lower() == "latest":
        if not tag:
            raise ValidationError(f"{service}: latest debe sustituirse por una versión concreta")
        return f"{resolved[:colon]}:{tag}"
    return resolved


def _render_environment(environment: object, answers: ImportAnswers, secret_names: set[str]) -> object:
    if isinstance(environment, dict):
        result: dict[str, object] = {}
        for key, raw in environment.items():
            name = str(key)
            if _SECRET_RE.search(name) and isinstance(raw, str) and raw and "${" not in raw:
                secret_names.add(name)
                result[name] = "${" + name + ":?Define " + name + "}"
            elif isinstance(raw, str):
                result[name] = _replace_variables(raw, answers, secret_names=secret_names)
            else:
                result[name] = raw
        return result
    if isinstance(environment, list):
        result_list: list[object] = []
        for item in environment:
            if isinstance(item, str):
                name, separator, raw = item.partition("=")
                if separator and _SECRET_RE.search(name) and raw and "${" not in raw:
                    secret_names.add(name)
                    result_list.append(name + "=${" + name + ":?Define " + name + "}")
                else:
                    result_list.append(_replace_variables(item, answers, secret_names=secret_names))
            else:
                result_list.append(item)
        return result_list
    return environment




def _strip_import_only_fields(service: dict[str, object]) -> None:
    for field in (
        "build", "container_name", "env_file", "label_file", "profiles",
        "deploy", "labels", "links", "pull_policy",
    ):
        service.pop(field, None)


def _harden_service(
    service_name: str,
    service: dict[str, object],
    answers: ImportAnswers,
    secret_names: set[str],
    added_capabilities: set[str],
) -> None:
    service["image"] = _image_with_tag(str(service.get("image", "")), service_name, answers)
    if "environment" in service:
        service["environment"] = _render_environment(service["environment"], answers, secret_names)
    capabilities = [
        str(item).upper()
        for item in _sequence(service.get("cap_add"), label=f"{service_name}.cap_add")
    ]
    added_capabilities.update(capabilities)
    service["init"] = bool(service.get("init", True))
    security_options = [
        str(item)
        for item in _sequence(service.get("security_opt"), label=f"{service_name}.security_opt")
        if not str(item).startswith("no-new-privileges")
    ]
    service["security_opt"] = [*security_options, "no-new-privileges:true"]
    service["restart"] = str(service.get("restart", "unless-stopped"))
    service["logging"] = {
        "driver": "local",
        "options": {"max-size": "20m", "max-file": "5"},
    }


def _transform_ports(service_name: str, service: dict[str, object], answers: ImportAnswers) -> None:
    raw_ports = _sequence(service.pop("ports", None), label=f"{service_name}.ports")
    kept_ports = [item for item in raw_ports if _port_key(service_name, item) in answers.keep_ports]
    if kept_ports:
        service["ports"] = kept_ports
    expose = [str(item) for item in _sequence(service.get("expose"), label=f"{service_name}.expose")]
    is_proxy = answers.access is not AccessMode.NONE and service_name == answers.proxy_service
    if is_proxy and str(answers.proxy_port) not in {item.split("/", 1)[0] for item in expose}:
        expose.append(str(answers.proxy_port))
    if expose:
        service["expose"] = expose
    else:
        service.pop("expose", None)


def _transform_mounts(
    service_name: str,
    service: dict[str, object],
    candidates_by_identity: dict[tuple[str, str, str], object],
) -> None:
    transformed: list[object] = []
    for raw_mount in _sequence(service.get("volumes"), label=f"{service_name}.volumes"):
        kind, mount_source, target, read_only = _mount_parts(raw_mount)
        if kind == "tmpfs" or (mount_source in {"/etc/localtime", "/etc/timezone"} and read_only):
            transformed.append(raw_mount)
            continue
        candidate = candidates_by_identity.get((service_name, mount_source, target))
        if candidate is None:
            continue
        env_name = getattr(candidate, "env_name")
        transformed.append({
            "type": "bind",
            "source": "${" + env_name + ":?Define " + env_name + "}",
            "target": target,
            "read_only": read_only,
            "bind": {"create_host_path": False},
        })
    if transformed:
        service["volumes"] = transformed
    else:
        service.pop("volumes", None)


def _service_networks(analysis: ComposeAnalysis, answers: ImportAnswers, service_name: str) -> list[str]:
    summary = next(item for item in analysis.services if item.name == service_name)
    networks = ["backend"] if summary.role in {"database", "cache"} else ["backend", "egress"]
    if answers.access is not AccessMode.NONE and service_name == answers.proxy_service:
        networks.append("proxy")
    return networks


def _transform_service(
    analysis: ComposeAnalysis,
    answers: ImportAnswers,
    service_name: str,
    raw_service: object,
    candidates_by_identity: dict[tuple[str, str, str], object],
    secret_names: set[str],
    added_capabilities: set[str],
) -> dict[str, object]:
    service = _mapping(copy.deepcopy(raw_service), label=f"services.{service_name}")
    _strip_import_only_fields(service)
    _harden_service(service_name, service, answers, secret_names, added_capabilities)
    _transform_ports(service_name, service, answers)
    _transform_mounts(service_name, service, candidates_by_identity)
    service["networks"] = _service_networks(analysis, answers, service_name)
    return service

class ModuleGenerator:
    def __init__(self, apps_dir: Path, cache_dir: Path) -> None:
        self.apps_dir = apps_dir
        self.cache_dir = cache_dir

    def _transform_compose(self, analysis: ComposeAnalysis, answers: ImportAnswers) -> tuple[JsonObject, set[str], tuple[str, ...]]:
        source = copy.deepcopy(analysis.compose)
        raw_services = _mapping(source.get("services"), label="services")
        candidates_by_identity: dict[tuple[str, str, str], object] = {
            (item.service, item.source, item.target): item for item in analysis.storage
        }
        secret_names = {item.name for item in analysis.variables if item.secret}
        added_capabilities: set[str] = set()
        services = {
            service_name: _transform_service(
                analysis,
                answers,
                service_name,
                raw_service,
                candidates_by_identity,
                secret_names,
                added_capabilities,
            )
            for service_name, raw_service in raw_services.items()
        }
        networks: dict[str, object] = {
            "backend": {"driver": "bridge", "internal": True},
            "egress": {"driver": "bridge"},
        }
        if answers.access is not AccessMode.NONE:
            networks["proxy"] = {"external": True, "name": "${PROXY_NETWORK:-proxy}"}
        result: JsonObject = {
            "name": answers.app_id,
            "services": services,
            "networks": networks,
        }
        return result, secret_names, tuple(sorted(added_capabilities))

    @staticmethod
    def _app_manifest(analysis: ComposeAnalysis, answers: ImportAnswers, capabilities: tuple[str, ...]) -> JsonObject:
        proxy_enabled = answers.access is not AccessMode.NONE
        storage = []
        for item in analysis.storage:
            preferred = answers.storage[item.resource_id]
            storage.append({
                "id": item.resource_id,
                "env": item.env_name,
                "class": item.resource_class,
                "preferred": preferred.value,
                "local": item.resource_id,
                "nas": f"{answers.app_id}/{item.resource_id}" if item.network_allowed else "",
                "network_allowed": item.network_allowed,
                "write_ids": [],
                "fallback_mode": "0750",
            })
        host_ports = [
            {"protocol": item.protocol, "port": item.published_port or item.container_port, "scope": "lan"}
            for item in analysis.ports if item.key() in answers.keep_ports
        ]
        return {
            "schema_version": 2,
            "id": answers.app_id,
            "name": answers.name,
            "description": answers.description[:240],
            "category": answers.category,
            "status": "active" if answers.activate else "draft",
            "homepage": answers.homepage,
            "order": 9000,
            "dependencies": {
                "required": ["nginx-proxy-manager"] if proxy_enabled else [],
                "optional": [],
            },
            "capabilities": {
                "proxy": proxy_enabled,
                "dns": proxy_enabled,
                "backup": bool(storage),
                "restore": bool(storage),
                "host_network": False,
            },
            "security": {
                "no_new_privileges": True,
                "privileged": "never",
                "capabilities": list(capabilities),
                "optional_features": [],
                "notes": ["Módulo generado mediante importación asistida; revisa IMPORT_REPORT.md antes de activarlo."],
            },
            "storage": storage,
            "host_ports": host_ports,
            "proxy": {
                "enabled": proxy_enabled,
                **({
                    "host": answers.proxy_service,
                    "port": answers.proxy_port,
                    "scheme": "http",
                    "websocket": True,
                    "default_access": answers.access.value,
                } if proxy_enabled else {}),
            },
            "dns": {"suggested_prefix": answers.app_id},
            "backup": {"supported": bool(storage), "consistency": "quiesced" if storage else "unknown"},
            "restore": {"supported": bool(storage), "documentation": f"apps/{answers.app_id}/README.md" if storage else ""},
            "health": {"strategy": "compose", "timeout": 600},
            "hooks": {
                "configure": "hooks/configure.sh",
                **({"backup": "hooks/backup.sh", "restore": "hooks/restore.sh"} if storage else {}),
            },
            "access": {"protocol": "http", "direct_port": None},
            "credentials": {
                "mode": "none",
                "onboarding_note": "Revisa la documentación de la aplicación para crear el primer usuario.",
                "fields": [],
            },
        }

    @staticmethod
    def _versions(analysis: ComposeAnalysis, answers: ImportAnswers, compose: JsonObject) -> JsonObject:
        services = _mapping(compose["services"], label="services")
        images = []
        for service_name in sorted(services):
            service = _mapping(services[service_name], label=f"services.{service_name}")
            image = service.get("image")
            if not isinstance(image, str) or not image.strip():
                raise ValidationError(f"{service_name}: falta una imagen fija")
            images.append({"name": service_name, "reference": image, "versioned": False})
        return {
            "schema_version": 1,
            "recommended": "imported",
            "provider": {"type": "static", "repository": "", "channel": "stable", "include_prereleases": False},
            "normalization": {"strip_prefix": "", "append_suffix": ""},
            "latest_requires_confirmation": True,
            "version_env": "APP_VERSION",
            "images": images,
            "compatibility": {
                "minimum_supported": "",
                "maximum_supported": "",
                "notes": ["Las versiones se han fijado durante la importación. Revisa manualmente futuras actualizaciones."],
            },
        }

    @staticmethod
    def _configure_hook(analysis: ComposeAnalysis, answers: ImportAnswers, secret_names: set[str]) -> str:
        lines = [
            "#!/usr/bin/env bash",
            "set -Eeuo pipefail",
            "IFS=$'\\n\\t'",
            "# shellcheck source=/dev/null",
            'source "$HOMELAB_LIB_DIR/hook-api.sh"',
            "",
        ]
        for name in sorted(secret_names):
            lines.append(f'{name.lower()}=$(hook_secret_get {name} 32)')
        lines.extend(("", 'cat > "$APP_DIR/.env" <<EOF', 'PROXY_NETWORK=$(env_quote "$HOMELAB_PROXY_NETWORK")', 'TZ=$(env_quote "$HOMELAB_TIMEZONE")'))
        for item in analysis.storage:
            lines.append(f'{item.env_name}=$(env_quote "$STORAGE_{item.env_name}")')
        for variable in analysis.variables:
            if variable.name in {"TZ", "PROXY_NETWORK"} or variable.name in {item.env_name for item in analysis.storage}:
                continue
            if variable.name in secret_names:
                lines.append(f'{variable.name}=$(env_quote "${variable.name.lower()}")')
            else:
                value = answers.variables.get(variable.name, variable.default or variable.suggested)
                if value:
                    escaped = value.replace('"', '\\"')
                    lines.append(f'{variable.name}=$(env_quote "{escaped}")')
        lines.extend(("EOF", ""))
        return "\n".join(lines)

    @staticmethod
    def _backup_hook(analysis: ComposeAnalysis) -> str:
        lines = [
            "#!/usr/bin/env bash",
            "set -Eeuo pipefail",
            "IFS=$'\\n\\t'",
            "# shellcheck source=/dev/null",
            'source "$HOMELAB_LIB_DIR/backup-api.sh"',
            "BACKUP_RESTART_REQUIRED=0",
            "trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM",
            "bstop",
        ]
        for item in analysis.storage:
            lines.append(f'btar "$(benv {item.env_name})" "$BACKUP_TMP/{item.resource_id}.tar.gz"')
        lines.extend(("brestart", "trap - EXIT INT TERM", ""))
        return "\n".join(lines)

    @staticmethod
    def _restore_hook(analysis: ComposeAnalysis) -> str:
        lines = [
            "#!/usr/bin/env bash",
            "set -Eeuo pipefail",
            "IFS=$'\\n\\t'",
            "# shellcheck source=/dev/null",
            'source "$HOMELAB_LIB_DIR/backup-api.sh"',
            "BACKUP_RESTART_REQUIRED=0",
            "trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM",
            "bstop",
        ]
        for item in analysis.storage:
            lines.append(f'buntar_restore "$RESTORE_SOURCE/{item.resource_id}.tar.gz" "$(benv {item.env_name})"')
        lines.extend(("brestart", "trap - EXIT INT TERM", ""))
        return "\n".join(lines)

    @staticmethod
    def _report(analysis: ComposeAnalysis, answers: ImportAnswers) -> str:
        level_labels = {RiskLevel.INFO: "Información", RiskLevel.WARNING: "Revisar", RiskLevel.BLOCKER: "Bloqueo"}
        lines = [
            f"# Informe de importación: {answers.name}",
            "",
            f"- Origen: `{analysis.source.final_source}`",
            f"- SHA-256 descargado: `{analysis.source.sha256}`",
            f"- Estado generado: `{'active' if answers.activate else 'draft'}`",
            f"- Acceso elegido: `{answers.access.value}`",
            "",
            "## Decisiones tomadas",
            "",
        ]
        for item in analysis.storage:
            lines.append(f"- `{item.resource_id}` ({item.resource_class}): `{answers.storage[item.resource_id].value}`.")
        if answers.access is not AccessMode.NONE:
            lines.append(f"- Proxy principal: `{answers.proxy_service}:{answers.proxy_port}`.")
        lines.extend(("", "## Hallazgos", ""))
        if not analysis.findings:
            lines.append("No se han encontrado avisos.")
        for finding in analysis.findings:
            lines.append(f"- **{level_labels[finding.level]} - {finding.code}:** {finding.title}. {finding.explanation}")
        lines.extend((
            "",
            "## Qué debes revisar antes de instalar",
            "",
            "1. Lee el README y este informe.",
            "2. Comprueba que todas las rutas persistentes están clasificadas correctamente.",
            "3. Verifica la documentación oficial de backup y restauración de la aplicación.",
            "4. Ejecuta `homelab validate-app " + answers.app_id + "`.",
            "5. Si el módulo está en borrador, cambia su estado únicamente después de probarlo.",
            "",
            "## Límites del análisis automático",
            "",
            "- No se ejecuta ni se inspecciona el código incluido dentro de las imágenes.",
            "- Las etiquetas se fijan, pero solo un digest garantiza una referencia inmutable.",
            "- Los backups generados son conservadores: detienen la aplicación, copian las rutas y la vuelven a iniciar.",
            "- Include, extends, builds y archivos externos quedan bloqueados para evitar lecturas implícitas del servidor.",
            "",
        ))
        return "\n".join(lines)

    @staticmethod
    def _machine_report(analysis: ComposeAnalysis, answers: ImportAnswers) -> JsonObject:
        return {
            "schema_version": 1,
            "source": {
                "location": analysis.source.final_source,
                "sha256": analysis.source.sha256,
                "local": analysis.source.local_path is not None,
            },
            "application": {
                "id": answers.app_id,
                "name": answers.name,
                "status": "active" if answers.activate else "draft",
                "access": answers.access.value,
                "proxy_service": answers.proxy_service or None,
                "proxy_port": answers.proxy_port or None,
            },
            "storage": [
                {
                    **item.to_mapping(),
                    "selected": answers.storage[item.resource_id].value,
                }
                for item in analysis.storage
            ],
            "accepted_risks": sorted(answers.accepted_risks),
            "kept_ports": sorted(answers.keep_ports),
            "findings": [item.to_mapping() for item in analysis.findings],
            "limitations": [
                "No se inspecciona el código contenido dentro de las imágenes.",
                "Una etiqueta de imagen puede cambiar en el registro si no está fijada por digest.",
                "Los procedimientos genéricos de backup y restauración deben contrastarse con la documentación oficial de la aplicación.",
                "Los archivos externos, contextos de build y mecanismos include/extends se bloquean en vez de descargarse implícitamente.",
            ],
        }

    @staticmethod
    def _readme(analysis: ComposeAnalysis, answers: ImportAnswers) -> str:
        return "\n".join((
            f"# {answers.name}",
            "",
            answers.description,
            "",
            "> Este módulo se creó mediante el importador asistido. Lee `IMPORT_REPORT.md` antes de activarlo.",
            "",
            "## Instalación",
            "",
            f"1. Ejecuta `homelab validate-app {answers.app_id}`.",
            "2. Revisa las rutas locales y del NAS.",
            f"3. Activa la aplicación con `homelab apps enable {answers.app_id}` cuando esté lista.",
            "4. Revisa el plan con `homelab plan` y aplícalo con `homelab apply`.",
            "",
            "## Copias de seguridad",
            "",
            "El módulo detiene la aplicación antes de copiar sus carpetas persistentes y la vuelve a iniciar al terminar.",
            "Confirma en la documentación oficial que este procedimiento es suficiente para la aplicación concreta.",
            "",
            f"Origen estudiado: {analysis.source.final_source}",
            "",
        ))

    def generate(self, analysis: ComposeAnalysis, answers: ImportAnswers, *, dry_run: bool = False) -> tuple[Path, Path]:
        self.apps_dir.mkdir(parents=True, exist_ok=True)
        destination = self.apps_dir / answers.app_id
        if destination.exists():
            raise ValidationError(f"Ya existe una aplicación con el nombre {answers.app_id}")
        compose, secrets, capabilities = self._transform_compose(analysis, answers)
        manifest = self._app_manifest(analysis, answers, capabilities)
        versions = self._versions(analysis, answers, compose)
        if dry_run:
            return destination, destination / "IMPORT_REPORT.md"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        staging_root = Path(tempfile.mkdtemp(prefix=f"import-{answers.app_id}-", dir=self.cache_dir))
        staging = staging_root / answers.app_id
        staging.mkdir()
        try:
            hooks = staging / "hooks"
            hooks.mkdir()
            (staging / "compose.yaml").write_text(yaml.safe_dump(compose, sort_keys=False, allow_unicode=True), encoding="utf-8")
            (staging / "app.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (staging / "versions.json").write_text(json.dumps(versions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (staging / "README.md").write_text(self._readme(analysis, answers), encoding="utf-8")
            report_path = staging / "IMPORT_REPORT.md"
            report_path.write_text(self._report(analysis, answers), encoding="utf-8")
            (staging / "IMPORT_REPORT.json").write_text(
                json.dumps(self._machine_report(analysis, answers), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            configure = hooks / "configure.sh"
            configure.write_text(self._configure_hook(analysis, answers, secrets), encoding="utf-8")
            configure.chmod(0o755)
            if analysis.storage:
                backup = hooks / "backup.sh"
                restore = hooks / "restore.sh"
                backup.write_text(self._backup_hook(analysis), encoding="utf-8")
                restore.write_text(self._restore_hook(analysis), encoding="utf-8")
                backup.chmod(0o755)
                restore.chmod(0o755)
            load_module(staging)
            os.replace(staging, destination)
            shutil.rmtree(staging_root, ignore_errors=True)
            return destination, destination / "IMPORT_REPORT.md"
        except BaseException:
            shutil.rmtree(staging_root, ignore_errors=True)
            raise
