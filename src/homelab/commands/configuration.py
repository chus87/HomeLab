from __future__ import annotations

import argparse
import json
import os
import shlex
from pathlib import Path
from typing import cast

from ..atomic import atomic_write_text
from ..config import default_config, migrate_config
from ..config_validation import validate_config
from ..errors import ConfigurationError, ValidationError
from ..models.configuration import AccessMode, settings_from_json
from ..operations.domains import validate_domain
from ..prompts import PromptPort
from ..runtime import Runtime
from ..types import JsonObject, JsonValue
from ..use_cases import ConfigurationUseCase
from .common import confirm, ensure_admin, prompt, prompt_port, reload_runtime, selected_ids


def _use_case(runtime: Runtime) -> ConfigurationUseCase:
    return ConfigurationUseCase(runtime.catalog)


def _text(runtime: Runtime, port: PromptPort | None, question: str, default: str = "") -> str:
    return port.text(question, default) if port else prompt(runtime.context, question, default)


def _secret(runtime: Runtime, port: PromptPort | None, question: str) -> str:
    return port.secret(question) if port else prompt(runtime.context, question, secret=True)


def _confirm(runtime: Runtime, port: PromptPort | None, question: str, default: bool) -> bool:
    return port.confirm(question, default) if port else confirm(runtime.context, question, default)


def configure_storage(runtime: Runtime, port: PromptPort | None = None) -> dict[str, object]:
    if runtime.context.non_interactive:
        storage = runtime.storage.configure_automatic()
    else:
        mounts = runtime.storage.network_mounts()
        runtime.ui.header("Dónde quieres guardar tus datos")
        runtime.ui.print("1) Recomendado: usar el NAS para archivos grandes y el SSD para bases de datos")
        runtime.ui.print("2) Guardarlo todo en el SSD del servidor")
        runtime.ui.print("3) Elegir un uso híbrido con el NAS")
        choice = _text(runtime, port, "Elige una opción", "1")
        mode = {"1": "auto", "2": "local", "3": "hybrid"}.get(choice, "auto")
        if mode == "hybrid" and not mounts:
            if _confirm(runtime, port, "Todavía no veo el NAS montado. ¿Quieres que abra ahora el asistente de montaje?", True):
                runtime.runner.run(
                    [str(runtime.context.source_root / "system/mount-nas.sh")],
                    capture=False,
                    timeout=3600,
                )
                mounts = runtime.storage.network_mounts()
            if not mounts:
                raise ConfigurationError("No he encontrado ningún NAS montado. Revisa el montaje y vuelve a intentarlo.")
        storage = runtime.settings.storage.to_mapping()
        storage["mode"] = mode
        storage["pinned"] = False
        storage = runtime.storage.configure_automatic(storage)

    runtime.application.configuration_session.set_storage(storage)
    runtime.ui.ok(
        f"Listo. Usaré {storage['active_backend']} como almacenamiento principal y guardaré los backups en {storage['backup_root']}"
    )
    return storage


def cmd_storage(runtime: Runtime, _args: argparse.Namespace) -> int:
    configure_storage(runtime)
    return 0

def configure_backup(runtime: Runtime, port: PromptPort | None = None) -> None:
    current = runtime.settings.backup
    backend = _text(runtime, port, "¿Qué sistema quieres usar para las copias? (filesystem/restic)", current.backend).lower()
    if backend not in {"filesystem", "restic"}:
        raise ValidationError("Backend de backup no válido")
    repository = current.restic_repository
    password_file = current.restic_password_file
    if backend == "restic":
        repository = _text(runtime, port,
            "¿Dónde está o estará el repositorio de Restic?",
            repository or str(Path(runtime.settings.storage.backup_root) / "restic"),
        )
        password_file = _text(runtime, port,
            "¿Dónde quieres guardar la contraseña de Restic?",
            password_file or str(runtime.context.paths.secrets_dir / "restic-password"),
        )
        path = Path(password_file)
        if not path.exists():
            password = _secret(runtime, port, "Escribe una contraseña nueva para Restic")
            if not password:
                raise ConfigurationError("La contraseña Restic no puede quedar vacía")
            if "\n" in password or "\r" in password:
                raise ValidationError("La contraseña Restic contiene saltos de línea")
            atomic_write_text(path, password + "\n", mode=0o600)

    runtime.application.configuration_session.set_backup(
        backend=backend,
        repository=repository,
        password_file=password_file,
    )


def configure_domains(runtime: Runtime, port: PromptPort | None = None) -> None:
    ensure_admin(runtime) if port is None else ensure_admin(runtime, port)
    base = _text(runtime, port,
        "¿Qué dominio base de DuckDNS quieres usar? Déjalo vacío si no quieres acceso desde Internet",
        runtime.settings.duckdns.base_domain,
    )
    if base:
        base = validate_domain(base)
    runtime.application.configuration_session.set_duckdns(base_domain=base)

    for app_id in selected_ids(runtime):
        module = runtime.catalog.get(app_id)
        if not module.proxy.enabled or app_id == "nginx-proxy-manager":
            continue
        item = runtime.settings.application(app_id)
        proposed = item.domain or (f"{module.dns_prefix}.{base}" if base else "")
        domain = _text(runtime, port, f"Nombre de acceso para {module.name} (déjalo vacío si no quieres publicarla)", proposed)
        access: AccessMode = "none"
        if domain:
            domain = validate_domain(domain)
            raw = _text(runtime, port,
                "Acceso: escribe LAN, PUBLIC o NONE",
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
                raise ValidationError("No he entendido el tipo de acceso. Usa LAN, PUBLIC o NONE.")
            access = cast(AccessMode, normalized)
        runtime.application.configuration_session.set_application_domain(
            app_id=app_id,
            domain=domain,
            access=access,
        )


def _config_path(key: str) -> tuple[str, ...]:
    path = tuple(part for part in key.split(".") if part)
    if not path:
        raise ValidationError("La clave de configuración no puede quedar vacía")
    return path


def _read_path(data: object, path: tuple[str, ...]) -> JsonValue:
    current = data
    for part in path:
        if not isinstance(current, dict) or part not in current:
            raise ValidationError(f"Clave de configuración desconocida: {'.'.join(path)}")
        current = current[part]
    return cast(JsonValue, current)


def _write_path(data: JsonObject, path: tuple[str, ...], value: JsonValue) -> JsonObject:
    current: JsonObject = data
    for part in path[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            raise ValidationError(f"{part} no es un objeto de configuración")
        current = cast(JsonObject, child)
    current[path[-1]] = value
    return data


def _parse_typed_value(raw: str, current: JsonValue, *, key: str) -> JsonValue:
    normalized = raw.strip()
    if isinstance(current, bool):
        values = {"true": True, "false": False, "sí": True, "si": True, "no": False, "1": True, "0": False}
        try:
            return values[normalized.lower()]
        except KeyError as exc:
            raise ValidationError(f"{key} requiere un booleano: true o false") from exc
    if isinstance(current, int) and not isinstance(current, bool):
        try:
            return int(normalized, 10)
        except ValueError as exc:
            raise ValidationError(f"{key} requiere un entero") from exc
    if isinstance(current, list):
        try:
            value: object = json.loads(normalized)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{key} requiere una lista JSON explícita") from exc
        if not isinstance(value, list):
            raise ValidationError(f"{key} requiere una lista JSON")
        return cast(JsonValue, value)
    if current is None:
        if normalized.lower() not in {"null", "none"}:
            raise ValidationError(f"{key} solo admite un valor nulo")
        return None
    if isinstance(current, str):
        if normalized.startswith('"') and normalized.endswith('"'):
            try:
                decoded: object = json.loads(normalized)
            except json.JSONDecodeError as exc:
                raise ValidationError(f"{key} contiene una cadena JSON inválida") from exc
            return cast(str, decoded)
        return raw
    raise ValidationError(f"Tipo de configuración no editable desde CLI: {key}")


def _default_runtime_config(runtime: Runtime) -> JsonObject:
    data = default_config(runtime.config_store.user, runtime.config_store.home)
    apps: JsonObject = {}
    for app_id, module in runtime.catalog.active().items():
        apps[app_id] = {
            "selected": False,
            "version": module.versions.recommended,
            "domain": "",
            "access": "none",
            "uses_nas": False,
            "storage_paths": {},
            "features": [],
        }
    data["apps"] = apps
    return data


def _flatten(data: object, prefix: str = "") -> list[tuple[str, JsonValue]]:
    if not isinstance(data, dict):
        return [(prefix, cast(JsonValue, data))]
    rows: list[tuple[str, JsonValue]] = []
    for key in sorted(data):
        name = f"{prefix}.{key}" if prefix else key
        value = data[key]
        if isinstance(value, dict):
            rows.extend(_flatten(value, name))
        else:
            rows.append((name, cast(JsonValue, value)))
    return rows


def _diff(left: object, right: object, prefix: str = "") -> list[dict[str, object]]:
    if isinstance(left, dict) and isinstance(right, dict):
        changes: list[dict[str, object]] = []
        for key in sorted(set(left) | set(right)):
            name = f"{prefix}.{key}" if prefix else key
            if key not in left:
                changes.append({"key": name, "before": None, "after": right[key]})
            elif key not in right:
                changes.append({"key": name, "before": left[key], "after": None})
            else:
                changes.extend(_diff(left[key], right[key], name))
        return changes
    return [] if left == right else [{"key": prefix, "before": left, "after": right}]


def _present_config(runtime: Runtime, data: object) -> None:
    if runtime.context.output_json or runtime.context.output_json_lines:
        runtime.ui.json(data)
        return
    if isinstance(data, dict):
        runtime.ui.table(
            ["Clave", "Valor"],
            [(key, json.dumps(value, ensure_ascii=False)) for key, value in _flatten(data)],
        )
    else:
        runtime.ui.print(json.dumps(data, ensure_ascii=False))


def _edit_config(runtime: Runtime, *, dry_run: bool) -> int:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if not editor:
        raise ConfigurationError("Define VISUAL o EDITOR para usar `config edit`")
    import tempfile

    with tempfile.TemporaryDirectory(prefix="homelab-config-") as directory:
        candidate_path = Path(directory) / "config.json"
        atomic_write_text(
            candidate_path,
            json.dumps(runtime.config, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
        runtime.runner.run([*shlex.split(editor), str(candidate_path)], capture=False)
        try:
            edited: object = json.loads(candidate_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"El editor dejó una configuración inválida: {exc}") from exc
        if not isinstance(edited, dict):
            raise ValidationError("La configuración editada debe contener un objeto JSON")
        candidate = cast(JsonObject, edited)
        validate_config(candidate)
        changes = _diff(runtime.config, candidate)
        if dry_run:
            _present_config(runtime, {"changed": False, "dry_run": True, "diff": changes})
            return 0
        runtime.config_store.save(candidate)
        reload_runtime(runtime)
        _present_config(runtime, {"changed": True, "diff": changes})
        return 0


def cmd_config(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.config_action or "list"
    if action in {"show", "list"}:
        _present_config(runtime, runtime.config)
        return 0
    if action == "get":
        _present_config(runtime, {args.key: _read_path(runtime.config, _config_path(args.key))})
        return 0
    if action == "validate":
        validate_config(runtime.config)
        runtime.ui.json({"valid": True}) if (runtime.context.output_json or runtime.context.output_json_lines) else runtime.ui.ok("Configuración válida")
        return 0
    if action == "set":
        path = _config_path(args.key)
        current = _read_path(runtime.config, path)
        value = _parse_typed_value(args.value, current, key=args.key)
        candidate = _write_path(json.loads(json.dumps(runtime.config)), path, value)
        validate_config(candidate)
        if getattr(args, "config_dry_run", False):
            _present_config(runtime, {"changed": False, "dry_run": True, "diff": _diff(runtime.config, candidate)})
            return 0
        runtime.config_store.update_settings(lambda _settings: settings_from_json(candidate))
        reload_runtime(runtime)
        _present_config(runtime, {"changed": True, "key": args.key, "value": value})
        return 0
    if action == "unset":
        path = _config_path(args.key)
        default_value = _read_path(_default_runtime_config(runtime), path)
        candidate = _write_path(json.loads(json.dumps(runtime.config)), path, default_value)
        validate_config(candidate)
        if getattr(args, "config_dry_run", False):
            _present_config(runtime, {"changed": False, "dry_run": True, "diff": _diff(runtime.config, candidate)})
            return 0
        runtime.config_store.update_settings(lambda _settings: settings_from_json(candidate))
        reload_runtime(runtime)
        _present_config(runtime, {"changed": True, "key": args.key, "value": default_value})
        return 0
    if action == "diff":
        if args.path:
            source = Path(args.path).expanduser()
            try:
                other = json.loads(source.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigurationError(f"No se puede comparar con {source}: {exc}") from exc
            if not isinstance(other, dict):
                raise ValidationError("El fichero de comparación debe contener un objeto JSON")
        else:
            other = _default_runtime_config(runtime)
        _present_config(runtime, {"differences": _diff(other, runtime.config)})
        return 0
    if action == "export":
        if args.path:
            target = Path(args.path).expanduser()
            from ..atomic import atomic_write_json

            atomic_write_json(target, runtime.config)
            _present_config(runtime, {"exported_to": str(target)})
        else:
            _present_config(runtime, runtime.config)
        return 0
    if action == "import":
        source = Path(args.path).expanduser()
        try:
            loaded: object = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"No se puede importar {source}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ValidationError("La configuración importada debe contener un objeto JSON")
        migrated = migrate_config(cast(JsonObject, loaded), runtime.config_store.user, runtime.config_store.home)
        validate_config(migrated)
        changes = _diff(runtime.config, migrated)
        if getattr(args, "config_dry_run", False):
            _present_config(runtime, {"imported": False, "dry_run": True, "diff": changes})
            return 0
        runtime.config_store.save(migrated)
        reload_runtime(runtime)
        _present_config(runtime, {"imported": True, "source": str(source), "diff": changes})
        return 0
    if action == "edit":
        return _edit_config(runtime, dry_run=getattr(args, "config_dry_run", False))
    raise ValidationError(f"Subcomando config desconocido: {action}")
