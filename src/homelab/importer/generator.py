from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import cast

import yaml

from ..catalog import load_module
from ..errors import ValidationError
from ..types import JsonObject
from .associated_files import AssociatedFileKind
from .backup_strategies import BackupStrategyKind, BackupStrategyRegistry
from .models import AccessMode, ComposeAnalysis, ImportAnswers, RiskLevel
from .rules import DecisionAction
from .typed_compose import EnvironmentFileScope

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
        kind = "bind" if source.startswith((".", "/")) or "${" in source else "volume"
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
    if not resolved:
        return ""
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


_LEGACY_RISK_BY_FIELD: dict[str, str] = {
    "cap_add": "ADDED_CAPABILITIES",
    "security_opt": "CUSTOM_SECURITY_OPTIONS",
    "privileged": "PRIVILEGED_CONTAINER",
    "devices": "HOST_DEVICES",
    "gpus": "GPU_ACCESS",
    "network_mode": "HOST_NETWORK",
    "pid": "HOST_PID_NAMESPACE",
    "ipc": "HOST_IPC_NAMESPACE",
    "use_api_socket": "DOCKER_API_ACCESS",
    "volumes_from": "VOLUMES_FROM",
    "build": "LOCAL_BUILD",
    "env_file": "ENV_FILE",
    "configs": "EXTERNAL_CONFIGS",
    "secrets": "EXTERNAL_SECRETS",
}


def _decision(answers: ImportAnswers, service: str, field: str, default: DecisionAction) -> DecisionAction:
    for item in answers.risk_decisions:
        if item.service == service and item.field == field:
            return item.action
    legacy_code = _LEGACY_RISK_BY_FIELD.get(field)
    if legacy_code is not None and legacy_code in answers.accepted_risks:
        return DecisionAction.PRESERVE
    return default


def _strip_import_only_fields(service_name: str, service: dict[str, object], answers: ImportAnswers) -> None:
    for field in ("container_name", "profiles", "deploy", "pull_policy", "develop"):
        service.pop(field, None)
    for field in ("labels", "links", "label_file"):
        if _decision(answers, service_name, field, DecisionAction.REMOVE) is not DecisionAction.PRESERVE:
            service.pop(field, None)
    for field in ("build", "configs", "secrets", "volumes_from", "external_links", "provider"):
        action = _decision(answers, service_name, field, DecisionAction.REMOVE)
        if action in {DecisionAction.REMOVE, DecisionAction.REMAP}:
            service.pop(field, None)
    if "build" in service:
        build = service["build"]
        context = f"./external/{service_name}-build"
        if isinstance(build, str):
            service["build"] = context
        elif isinstance(build, dict):
            normalized_build = copy.deepcopy(build)
            normalized_build["context"] = context
            service["build"] = normalized_build
    if "label_file" in service:
        raw_labels = service["label_file"]
        values = [raw_labels] if isinstance(raw_labels, str) else _sequence(raw_labels, label=f"{service_name}.label_file")
        service["label_file"] = [f"./external/{PurePosixPath(str(item)).name}" for item in values]
    extends = service.get("extends")
    if isinstance(extends, dict) and isinstance(extends.get("file"), str):
        normalized_extends = copy.deepcopy(extends)
        normalized_extends["file"] = f"./external/{PurePosixPath(str(extends['file'])).name}"
        service["extends"] = normalized_extends
    if "env_file" in service:
        action = _decision(answers, service_name, "env_file", DecisionAction.PROVIDE_FILES)
        if action is DecisionAction.REMOVE:
            service.pop("env_file", None)
        else:
            raw_files = service["env_file"]
            values = [raw_files] if isinstance(raw_files, (str, dict)) else _sequence(raw_files, label=f"{service_name}.env_file")
            normalized: list[object] = []
            for value in values:
                if isinstance(value, str):
                    normalized.append(f"./env/{PurePosixPath(value).name}")
                else:
                    item = _mapping(copy.deepcopy(value), label=f"{service_name}.env_file")
                    item["path"] = f"./env/{PurePosixPath(str(item.get('path', ''))).name}"
                    normalized.append(item)
            service["env_file"] = normalized


def _harden_service(
    analysis: ComposeAnalysis,
    service_name: str,
    service: dict[str, object],
    answers: ImportAnswers,
    secret_names: set[str],
    added_capabilities: set[str],
) -> None:
    image = _image_with_tag(str(service.get("image", "")), service_name, answers)
    if image:
        service["image"] = image
    elif "build" not in service:
        raise ValidationError(f"{service_name}: falta una imagen o un contexto de build autorizado")
    if "environment" in service:
        service["environment"] = _render_environment(service["environment"], answers, secret_names)
    capabilities = [str(item).upper() for item in _sequence(service.get("cap_add"), label=f"{service_name}.cap_add")]
    if _decision(answers, service_name, "cap_add", DecisionAction.REMOVE) is DecisionAction.REMOVE:
        service.pop("cap_add", None)
        capabilities = []
    added_capabilities.update(capabilities)
    for field in ("privileged", "devices", "gpus", "network_mode", "pid", "ipc", "userns_mode", "uts", "cgroup", "use_api_socket", "oom_kill_disable"):
        action = _decision(answers, service_name, field, DecisionAction.REMOVE)
        if action in {DecisionAction.REMOVE, DecisionAction.REMAP}:
            service.pop(field, None)
    service["init"] = bool(service.get("init", True))
    existing_security = [
        str(item)
        for item in _sequence(service.get("security_opt"), label=f"{service_name}.security_opt")
        if not str(item).startswith("no-new-privileges")
    ]
    if _decision(answers, service_name, "security_opt", DecisionAction.REMOVE) is DecisionAction.REMOVE:
        existing_security = []
    service["security_opt"] = [*existing_security, "no-new-privileges:true"]
    role = next(item.role for item in analysis.services if item.name == service_name)
    service["restart"] = "no" if role == "task" else str(service.get("restart", "unless-stopped"))
    service["logging"] = {"driver": "local", "options": {"max-size": "20m", "max-file": "5"}}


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


def _mount_decision(source: str, answers: ImportAnswers, service_name: str) -> DecisionAction:
    if "docker.sock" in source:
        for item in answers.risk_decisions:
            if item.service == service_name and item.code == "DOCKER_SOCKET_ACCESS":
                return item.action
        return DecisionAction.REMOVE
    if source.startswith("/"):
        for item in answers.risk_decisions:
            if item.service == service_name and item.code in {"UNSAFE_HOST_MOUNT", "ABSOLUTE_HOST_MOUNT"}:
                return item.action
        return DecisionAction.REMAP
    return DecisionAction.REMAP


def _transform_mounts(
    service_name: str,
    service: dict[str, object],
    candidates_by_identity: dict[tuple[str, str, str], object],
    answers: ImportAnswers,
) -> None:
    transformed: list[object] = []
    for raw_mount in _sequence(service.get("volumes"), label=f"{service_name}.volumes"):
        kind, mount_source, target, read_only = _mount_parts(raw_mount)
        if kind == "tmpfs" or (mount_source in {"/etc/localtime", "/etc/timezone"} and read_only):
            transformed.append(raw_mount)
            continue
        action = _mount_decision(mount_source, answers, service_name)
        if action in {DecisionAction.PRESERVE, DecisionAction.MANUAL}:
            transformed.append(raw_mount)
            continue
        if action is DecisionAction.REMOVE:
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
    _strip_import_only_fields(service_name, service, answers)
    _harden_service(analysis, service_name, service, answers, secret_names, added_capabilities)
    _transform_ports(service_name, service, answers)
    _transform_mounts(service_name, service, candidates_by_identity, answers)
    if "network_mode" not in service:
        service["networks"] = _service_networks(analysis, answers, service_name)
    return service


class ModuleGenerator:
    def __init__(self, apps_dir: Path, cache_dir: Path) -> None:
        self.apps_dir = apps_dir
        self.cache_dir = cache_dir

    def _transform_compose(self, analysis: ComposeAnalysis, answers: ImportAnswers) -> tuple[JsonObject, set[str], tuple[str, ...]]:
        source = analysis.compose.to_mapping()
        raw_services = _mapping(source.get("services"), label="services")
        candidates_by_identity: dict[tuple[str, str, str], object] = {
            (item.service, item.source, item.target): item for item in analysis.storage
        }
        secret_names = {item.name for item in analysis.variables if item.secret}
        if answers.environment:
            secret_names.update(answers.environment.secret_names)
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
        networks: dict[str, object] = {"backend": {"driver": "bridge", "internal": True}, "egress": {"driver": "bridge"}}
        if answers.access is not AccessMode.NONE:
            networks["proxy"] = {"external": True, "name": "${PROXY_NETWORK:-proxy}"}
        result: JsonObject = {"name": answers.app_id, "services": services, "networks": networks}
        for field in ("configs", "secrets"):
            if field in source and any(
                item.field == field and item.action in {DecisionAction.PRESERVE, DecisionAction.PROVIDE_FILES, DecisionAction.MANUAL}
                for item in answers.risk_decisions
            ):
                definitions = copy.deepcopy(source[field])
                if isinstance(definitions, dict):
                    for definition in definitions.values():
                        if isinstance(definition, dict) and isinstance(definition.get("file"), str):
                            basename = PurePosixPath(str(definition["file"])).name
                            definition["file"] = f"./{'env' if field == 'secrets' else 'external'}/{basename}"
                result[field] = definitions
        include = source.get("include")
        if include is not None and any(item.field == "include" and item.action in {DecisionAction.PRESERVE, DecisionAction.PROVIDE_FILES, DecisionAction.MANUAL} for item in answers.risk_decisions):
            values = [include] if isinstance(include, str) else include if isinstance(include, list) else []
            result["include"] = [f"./external/{PurePosixPath(str(item)).name}" for item in values if isinstance(item, str)]
        return result, secret_names, tuple(sorted(added_capabilities))

    @staticmethod
    def _app_manifest(analysis: ComposeAnalysis, answers: ImportAnswers, capabilities: tuple[str, ...]) -> JsonObject:
        proxy_enabled = answers.access is not AccessMode.NONE
        storage = [
            {
                "id": item.resource_id,
                "env": item.env_name,
                "class": item.resource_class,
                "preferred": answers.storage[item.resource_id].value,
                "local": item.resource_id,
                "nas": f"{answers.app_id}/{item.resource_id}" if item.network_allowed else "",
                "network_allowed": item.network_allowed,
                "write_ids": [],
                "fallback_mode": "0750",
            }
            for item in analysis.storage
        ]
        host_ports = [
            {"protocol": item.protocol, "port": item.published_port or item.container_port, "scope": "lan"}
            for item in analysis.ports if item.key() in answers.keep_ports
        ]
        manual = any(item.action is DecisionAction.MANUAL for item in answers.risk_decisions)
        return {
            "schema_version": 2,
            "id": answers.app_id,
            "name": answers.name,
            "description": answers.description[:240],
            "category": answers.category,
            "status": "active" if answers.activate and not manual else "draft",
            "homepage": answers.homepage,
            "order": 9000,
            "dependencies": {"required": ["nginx-proxy-manager"] if proxy_enabled else [], "optional": []},
            "capabilities": {"proxy": proxy_enabled, "dns": proxy_enabled, "backup": bool(storage), "restore": bool(storage), "host_network": False},
            "security": {
                "no_new_privileges": True,
                "privileged": "explicit" if any(item.code == "PRIVILEGED_CONTAINER" and item.action is DecisionAction.PRESERVE for item in answers.risk_decisions) else "never",
                "capabilities": list(capabilities),
                "optional_features": [],
                "notes": ["Módulo generado mediante importación asistida; revisa IMPORT_REPORT.md antes de activarlo."],
            },
            "storage": storage,
            "host_ports": host_ports,
            "proxy": {"enabled": proxy_enabled, **({"host": answers.proxy_service, "port": answers.proxy_port, "scheme": "http", "websocket": True, "default_access": answers.access.value} if proxy_enabled else {})},
            "dns": {"suggested_prefix": answers.app_id},
            "backup": {"supported": bool(storage), "consistency": "quiesced"},
            "restore": {"supported": bool(storage), "documentation": f"apps/{answers.app_id}/README.md" if storage else ""},
            "health": {"strategy": "compose", "timeout": 600},
            "hooks": {"configure": "hooks/configure.sh", **({"backup": "hooks/backup.sh", "restore": "hooks/restore.sh"} if storage else {})},
            "access": {"protocol": "http", "direct_port": None},
            "credentials": {"mode": "none", "onboarding_note": "Revisa la documentación de la aplicación para crear el primer usuario.", "fields": []},
        }

    @staticmethod
    def _versions(analysis: ComposeAnalysis, answers: ImportAnswers, compose: JsonObject) -> JsonObject:
        services = _mapping(compose["services"], label="services")
        images = []
        for service_name in sorted(services):
            service = _mapping(services[service_name], label=f"services.{service_name}")
            image = service.get("image")
            if isinstance(image, str) and image.strip():
                images.append({"name": service_name, "reference": image, "versioned": False})
        return {
            "schema_version": 1,
            "recommended": "imported",
            "provider": {"type": "static", "repository": "", "channel": "stable", "include_prereleases": False},
            "normalization": {"strip_prefix": "", "append_suffix": ""},
            "latest_requires_confirmation": True,
            "version_env": "APP_VERSION",
            "images": images,
            "compatibility": {"minimum_supported": "", "maximum_supported": "", "notes": ["Las versiones se han fijado durante la importación. Revisa manualmente futuras actualizaciones."]},
        }

    @staticmethod
    def _configure_hook(analysis: ComposeAnalysis, answers: ImportAnswers, secret_names: set[str]) -> str:
        required_files = [item.path for item in analysis.environment_files if item.required]
        if answers.associated:
            required_files.extend(
                item.reference.path
                for item in answers.associated.files
                if item.reference.kind is AssociatedFileKind.SECRET and item.reference.required
            )
        required_files = list(dict.fromkeys(required_files))
        lines = [
            "#!/usr/bin/env bash",
            "set -Eeuo pipefail",
            "IFS=$'\\n\\t'",
            "# shellcheck source=/dev/null",
            'source "$HOMELAB_LIB_DIR/hook-api.sh"',
            'mkdir -p "$APP_DIR/env"',
            'chmod 700 "$APP_DIR/env"',
        ]
        for name in required_files:
            safe_name = PurePosixPath(name).name
            lines.append(f'[[ -f "$APP_DIR/env/{safe_name}" && ! -L "$APP_DIR/env/{safe_name}" ]] || {{ hook_log "Falta env/{safe_name}"; exit 10; }}')
        for name in sorted(secret_names):
            if answers.environment and name in answers.environment.values:
                continue
            lines.append(f'{name.lower()}=$(hook_secret_get {name} 32)')
        lines.extend((
            'generated=$(mktemp --tmpdir="$APP_DIR" .nidoops-env.XXXXXX)',
            'trap \'rm -f "$generated"\' EXIT INT TERM',
            'chmod 600 "$generated"',
            'cat > "$generated" <<EOF',
            'PROXY_NETWORK=$(env_quote "$HOMELAB_PROXY_NETWORK")',
            'TZ=$(env_quote "$HOMELAB_TIMEZONE")',
            'NIDOOPS_ENV_DIR=$(env_quote "$APP_DIR/env")',
        ))
        for item in analysis.storage:
            lines.append(f'{item.env_name}=$(env_quote "$STORAGE_{item.env_name}")')
        environment_secret_names = answers.environment.secret_names if answers.environment else frozenset()
        for variable in analysis.variables:
            if variable.name in {"TZ", "PROXY_NETWORK", "NIDOOPS_ENV_DIR"} or variable.name in {item.env_name for item in analysis.storage}:
                continue
            if variable.name in environment_secret_names:
                continue
            if variable.name in secret_names:
                lines.append(f'{variable.name}=$(env_quote "${variable.name.lower()}")')
            else:
                value = answers.variables.get(variable.name, variable.default or variable.suggested)
                if value:
                    escaped = value.replace('"', '\\"')
                    lines.append(f'{variable.name}=$(env_quote "{escaped}")')
        lines.extend((
            "EOF",
            'args=(--output "$APP_DIR/.env")',
            '[[ -f "$APP_DIR/env/.env" ]] && args+=(--input "$APP_DIR/env/.env")',
            'args+=(--input "$generated")',
            'python3 "$HOMELAB_ROOT/tools/env_merge.py" "${args[@]}"',
            'rm -f "$generated"',
            'trap - EXIT INT TERM',
            "",
        ))
        return "\n".join(lines)

    @staticmethod
    def _backup_hook(analysis: ComposeAnalysis) -> str:
        strategies = BackupStrategyRegistry.detect(analysis)
        lines = ["#!/usr/bin/env bash", "set -Eeuo pipefail", "IFS=$'\\n\\t'", "# shellcheck source=/dev/null", 'source "$HOMELAB_LIB_DIR/backup-api.sh"', "BACKUP_RESTART_REQUIRED=0", "trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM"]
        online = [item for item in strategies if item.online]
        if not online:
            lines.append("bstop")
        commands = {
            BackupStrategyKind.POSTGRES: "hook_compose exec -T {service} sh -c 'pg_dumpall -U \"${POSTGRES_USER:-postgres}\"' > \"$BACKUP_TMP/{service}.sql\"",
            BackupStrategyKind.MYSQL: "hook_compose exec -T {service} sh -c 'mysqldump --all-databases -uroot -p\"${MYSQL_ROOT_PASSWORD}\"' > \"$BACKUP_TMP/{service}.sql\"",
            BackupStrategyKind.MONGODB: "hook_compose exec -T {service} mongodump --archive > \"$BACKUP_TMP/{service}.archive\"",
        }
        for strategy in online:
            lines.append(commands[strategy.kind].replace("{service}", strategy.service))
        for item in analysis.storage:
            lines.append(f'btar "$(benv {item.env_name})" "$BACKUP_TMP/{item.resource_id}.tar.gz"')
        lines.extend(("brestart", "trap - EXIT INT TERM", ""))
        return "\n".join(lines)

    @staticmethod
    def _restore_hook(analysis: ComposeAnalysis) -> str:
        strategies = BackupStrategyRegistry.detect(analysis)
        lines = ["#!/usr/bin/env bash", "set -Eeuo pipefail", "IFS=$'\\n\\t'", "# shellcheck source=/dev/null", 'source "$HOMELAB_LIB_DIR/backup-api.sh"', "BACKUP_RESTART_REQUIRED=0", "trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM", "bstop"]
        for item in analysis.storage:
            lines.append(f'buntar_restore "$RESTORE_SOURCE/{item.resource_id}.tar.gz" "$(benv {item.env_name})"')
        lines.append("brestart")
        for strategy in strategies:
            if strategy.kind is BackupStrategyKind.POSTGRES:
                lines.append(f'[[ ! -f "$RESTORE_SOURCE/{strategy.service}.sql" ]] || hook_compose exec -T {strategy.service} sh -c \'psql -U "${{POSTGRES_USER:-postgres}}"\' < "$RESTORE_SOURCE/{strategy.service}.sql"')
            elif strategy.kind is BackupStrategyKind.MYSQL:
                lines.append(f'[[ ! -f "$RESTORE_SOURCE/{strategy.service}.sql" ]] || hook_compose exec -T {strategy.service} sh -c \'mysql -uroot -p"${{MYSQL_ROOT_PASSWORD}}"\' < "$RESTORE_SOURCE/{strategy.service}.sql"')
            elif strategy.kind is BackupStrategyKind.MONGODB:
                lines.append(f'[[ ! -f "$RESTORE_SOURCE/{strategy.service}.archive" ]] || hook_compose exec -T {strategy.service} mongorestore --archive < "$RESTORE_SOURCE/{strategy.service}.archive"')
        lines.extend(("trap - EXIT INT TERM", ""))
        return "\n".join(lines)

    @staticmethod
    def _report(analysis: ComposeAnalysis, answers: ImportAnswers) -> str:
        labels = {RiskLevel.INFO: "Información", RiskLevel.WARNING: "Decisión", RiskLevel.BLOCKER: "Problema"}
        lines = [
            f"# Informe de importación: {answers.name}", "",
            f"- Origen: `{analysis.source.final_source}`",
            f"- SHA-256 estudiado: `{analysis.source.sha256}`",
            f"- Estado generado: `{'active' if answers.activate else 'draft'}`",
            f"- Acceso elegido: `{answers.access.value}`", "",
            "## Decisiones tomadas", "",
        ]
        for item in answers.risk_decisions:
            lines.append(f"- `{item.code}` en `{item.service or 'proyecto'}.{item.field}`: `{item.action.value}`. Huella `{item.fingerprint or 'n/a'}`.")
        for item in analysis.storage:
            lines.append(f"- `{item.resource_id}` ({item.resource_class}): `{answers.storage[item.resource_id].value}`.")
        if answers.environment:
            lines.append(f"- Ficheros de entorno revisados: {len(answers.environment.files)}; no se han copiado secretos al módulo.")
        if answers.access is not AccessMode.NONE:
            lines.append(f"- Proxy principal: `{answers.proxy_service}:{answers.proxy_port}`.")
        lines.extend(("", "## Hallazgos", ""))
        if not analysis.findings:
            lines.append("No se han encontrado avisos.")
        for finding in analysis.findings:
            lines.append(f"- **{labels[finding.level]} - {finding.code}:** {finding.title}. {finding.explanation}")
        lines.extend((
            "", "## Antes de instalar", "",
            "1. Deja los ficheros `.env` solicitados dentro de la carpeta `env` del directorio de ejecución de la aplicación.",
            "2. Revisa las decisiones avanzadas y las rutas del SSD/NAS.",
            "3. Ejecuta `nidoops validate-app " + answers.app_id + "`.",
            "4. Prueba los modos local e híbrido antes de activar el módulo.",
            "5. Revisa el plan y aplícalo únicamente cuando todo sea correcto.",
            "", "## Límites", "",
            "- No se inspecciona el código interno de las imágenes.",
            "- Las decisiones peligrosas se invalidan si cambia el valor autorizado.",
            "- Los procedimientos de backup detectados deben contrastarse con la documentación oficial.", "",
        ))
        return "\n".join(lines)

    @staticmethod
    def _machine_report(analysis: ComposeAnalysis, answers: ImportAnswers) -> JsonObject:
        return {
            "schema_version": 2,
            "brand": "NidoOps",
            "source": {"locations": list(analysis.compose.sources), "sha256": analysis.source.sha256, "local": analysis.source.local_path is not None},
            "application": {"id": answers.app_id, "name": answers.name, "status": "active" if answers.activate else "draft", "access": answers.access.value, "proxy_service": answers.proxy_service or None, "proxy_port": answers.proxy_port or None},
            "storage": [{**item.to_mapping(), "selected": answers.storage[item.resource_id].value} for item in analysis.storage],
            "environment": answers.environment.to_mapping() if answers.environment else {"files": [], "value_names": [], "secret_names": []},
            "associated_files": answers.associated.to_mapping() if answers.associated else {"files": []},
            "risk_decisions": [item.to_mapping() for item in answers.risk_decisions],
            "accepted_risks": sorted(answers.accepted_risks),
            "kept_ports": sorted(answers.keep_ports),
            "findings": [item.to_mapping() for item in analysis.findings],
        }

    @staticmethod
    def _readme(analysis: ComposeAnalysis, answers: ImportAnswers) -> str:
        return "\n".join((
            f"# {answers.name}", "", answers.description, "",
            "> Este módulo se creó con NidoOps mediante una importación asistida. Lee `IMPORT_REPORT.md` antes de activarlo.", "",
            "## Ficheros de entorno", "",
            "Coloca los `.env` solicitados en la carpeta `env` del directorio de ejecución de la aplicación. NidoOps comprobará sus permisos y no los incorporará al repositorio.", "",
            "## Instalación", "",
            f"1. Ejecuta `nidoops validate-app {answers.app_id}`.",
            "2. Revisa las rutas locales y del NAS.",
            f"3. Activa la aplicación con `nidoops apps enable {answers.app_id}` cuando esté lista.",
            "4. Revisa el plan con `nidoops plan` y aplícalo con `nidoops apply`.", "",
            f"Origen estudiado: {analysis.source.final_source}", "",
        ))

    @staticmethod
    def _environment_example(analysis: ComposeAnalysis, secret_names: set[str] | None = None) -> str:
        names = {item.name for item in analysis.variables}
        names.update(secret_names or set())
        for reference in analysis.environment_files:
            if reference.scope is EnvironmentFileScope.PROJECT:
                names.add("# Variables del .env original")
        return "\n".join(f"{name}=" if not name.startswith("#") else name for name in sorted(names)) + "\n"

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
            (staging / "env.example").write_text(self._environment_example(analysis, secrets), encoding="utf-8")
            report_path = staging / "IMPORT_REPORT.md"
            report_path.write_text(self._report(analysis, answers), encoding="utf-8")
            machine = self._machine_report(analysis, answers)
            (staging / "IMPORT_REPORT.json").write_text(json.dumps(machine, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            snapshot = {"schema_version": 1, "source_sha256": analysis.source.sha256, "compose": analysis.compose.to_mapping(), "decisions": [item.to_mapping() for item in answers.risk_decisions]}
            (staging / "IMPORT_SNAPSHOT.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            strategies = BackupStrategyRegistry.detect(analysis)
            (staging / "BACKUP_STRATEGIES.json").write_text(json.dumps({"strategies": [{"service": item.service, "kind": item.kind.value, "online": item.online} for item in strategies]}, indent=2) + "\n", encoding="utf-8")
            if answers.associated:
                answers.associated.copy_public(staging / "external")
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
