from __future__ import annotations

import argparse

from ..errors import ConfigurationError, HomelabError, ValidationError
from ..prompts import ConsolePrompt, PromptPort
from ..runtime import Runtime
from ..use_cases import CatalogUseCase
from .common import latest_for, parse_selection, reload_runtime


def _use_case(runtime: Runtime) -> CatalogUseCase:
    return CatalogUseCase(runtime.catalog)


def _prompt_port(runtime: Runtime) -> PromptPort:
    port = getattr(runtime, "prompt", None)
    return port if port is not None else ConsolePrompt(input_func=input)


def cmd_catalog(runtime: Runtime, _args: argparse.Namespace) -> int:
    rows = [
        (module.id, module.name, module.category, module.status, module.versions.recommended, module.description)
        for module in sorted(runtime.catalog.modules.values(), key=lambda item: (item.order, item.name.lower()))
    ]
    if runtime.context.output_json:
        runtime.ui.json(
            [
                {
                    "id": row[0],
                    "name": row[1],
                    "category": row[2],
                    "status": row[3],
                    "recommended": row[4],
                    "description": row[5],
                }
                for row in rows
            ]
        )
    else:
        runtime.ui.table(
            ["ID", "Aplicación", "Categoría", "Estado", "Recomendada", "Descripción"],
            rows,
        )
    return 0


def _active_apps(runtime: Runtime):
    return sorted(
        runtime.catalog.active().values(),
        key=lambda item: (item.order, item.name.lower()),
    )


def _list_apps(runtime: Runtime, _args: argparse.Namespace) -> int:
    installed = {item.app_id: item for item in runtime.state.installed_applications()}
    rows = []
    for module in _active_apps(runtime):
        item = runtime.settings.application(module.id)
        installed_item = installed.get(module.id)
        rows.append(
            (
                module.id,
                "sí" if item.selected else "no",
                installed_item.version if installed_item else "—",
                module.name,
            )
        )
    runtime.ui.table(["ID", "Seleccionada", "Instalada", "Aplicación"], rows)
    return 0


def _list_enabled_apps(runtime: Runtime, _args: argparse.Namespace) -> int:
    for app_id in _use_case(runtime).selected_ids(runtime.settings):
        runtime.ui.print(app_id)
    return 0


def _show_app_features(runtime: Runtime, args: argparse.Namespace) -> int:
    module = runtime.catalog.get(args.app_id)
    supported = module.security.optional_features
    enabled = set(runtime.settings.application(module.id).features)
    rows = [(feature, "sí" if feature in enabled else "no") for feature in supported]
    if runtime.context.output_json:
        runtime.ui.json(
            {
                "application": module.id,
                "features": [
                    {"id": feature, "enabled": state == "sí"}
                    for feature, state in rows
                ],
            }
        )
    elif rows:
        runtime.ui.table(["Función", "Activada"], rows)
    else:
        runtime.ui.print(f"{module.id} no declara funciones opcionales")
    return 0


def _set_app_feature(runtime: Runtime, args: argparse.Namespace) -> int:
    enabled = args.state == "enable"
    use_case = _use_case(runtime)
    runtime.config_store.update_settings(
        lambda settings: use_case.set_feature(
            settings,
            app_id=args.app_id,
            feature=args.feature,
            enabled=enabled,
        )
    )
    reload_runtime(runtime)
    state = "activada" if enabled else "desactivada"
    runtime.ui.ok(
        f"{args.app_id}/{args.feature}: {state}. Ejecuta homelab plan y homelab apply."
    )
    return 0


def _set_apps_enabled(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.apps_action
    if not args.app_ids:
        raise ValidationError(f"apps {action} necesita una aplicación")
    selected = action == "enable"
    use_case = _use_case(runtime)
    runtime.config_store.update_settings(
        lambda settings: use_case.set_selected(
            settings,
            app_ids=tuple(args.app_ids),
            selected=selected,
        ).settings
    )
    reload_runtime(runtime)
    verb = "iniciar" if selected else "detener"
    runtime.ui.ok(
        f"Selección guardada. Ejecuta homelab plan y homelab apply para {verb} los servicios."
    )
    return 0


def _select_apps(runtime: Runtime, _args: argparse.Namespace) -> int:
    if runtime.context.non_interactive:
        raise ConfigurationError("apps select requiere una terminal interactiva")
    active = _active_apps(runtime)
    runtime.ui.header("SELECCIÓN DE APLICACIONES")
    installed = {item.app_id: item for item in runtime.state.installed_applications()}
    rows = []
    for index, module in enumerate(active, 1):
        item = runtime.settings.application(module.id)
        installed_item = installed.get(module.id)
        rows.append(
            (
                index,
                "X" if item.selected else " ",
                module.name,
                installed_item.version if installed_item else "",
                module.description,
            )
        )
    runtime.ui.table(["Nº", "", "Aplicación", "Instalada", "Descripción"], rows)
    choice = _prompt_port(runtime).text(
        "Números/rangos (1,3-5), A=todas, N=ninguna, Enter=mantener"
    )
    selection = parse_selection(choice, len(active))
    if selection is None:
        return 0
    use_case = _use_case(runtime)
    runtime.config_store.update_settings(
        lambda settings: use_case.select_indexes(settings, indexes=selection).settings
    )
    reload_runtime(runtime)
    runtime.ui.ok("Selección guardada")
    return 0


def cmd_apps(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.apps_action or "select"
    handlers = {
        "list": _list_apps,
        "enabled": _list_enabled_apps,
        "features": _show_app_features,
        "feature": _set_app_feature,
        "enable": _set_apps_enabled,
        "disable": _set_apps_enabled,
        "select": _select_apps,
    }
    try:
        handler = handlers[action]
    except KeyError as exc:
        raise ValidationError(f"Subcomando apps desconocido: {action}") from exc
    return handler(runtime, args)


def _resolve_version(runtime: Runtime, app_id: str, choice: str) -> str:
    module = runtime.catalog.get(app_id)
    if choice == "recommended":
        return module.versions.recommended
    if choice == "latest":
        return latest_for(runtime, app_id)
    return choice


def cmd_versions(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.versions_action or "list"
    use_case = _use_case(runtime)
    apps = use_case.selected_ids(runtime.settings) or tuple(runtime.catalog.active())
    if action in {"list", "check", "refresh"}:
        rows = []
        for app_id in apps:
            module = runtime.catalog.get(app_id)
            installed = runtime.state.installed_application(app_id)
            selected = runtime.version_lock.selected(app_id, runtime.catalog, runtime.config)
            latest = "—"
            if action in {"check", "refresh"}:
                try:
                    latest = latest_for(runtime, app_id)
                except HomelabError as exc:
                    latest = f"ERROR: {exc}"
            rows.append(
                (
                    app_id,
                    installed.version if installed else "—",
                    module.versions.recommended,
                    selected,
                    latest,
                )
            )
        runtime.ui.table(
            ["Aplicación", "Instalada", "Recomendada", "Seleccionada", "Última"],
            rows,
        )
        return 0
    if action == "set":
        version = _resolve_version(runtime, args.app_id, args.version)
        runtime.config_store.update_settings(
            lambda settings: use_case.set_version(
                settings,
                app_id=args.app_id,
                version=version,
            )
        )
        reload_runtime(runtime)
        runtime.ui.ok(f"{args.app_id}: versión seleccionada {version}")
        return 0
    if action == "select":
        if runtime.context.non_interactive:
            raise ConfigurationError("versions select requiere una terminal")
        for app_id in use_case.selected_ids(runtime.settings):
            module = runtime.catalog.get(app_id)
            current = runtime.version_lock.selected(app_id, runtime.catalog, runtime.config)
            runtime.ui.print(
                f"\n{module.name}: actual={current}, recomendada={module.versions.recommended}"
            )
            value = _prompt_port(runtime).text(
                "Enter=mantener, R=recomendada, L=última, o escribe versión"
            ).strip()
            if not value:
                continue
            choice = {"R": "recommended", "L": "latest"}.get(value.upper(), value)
            version = _resolve_version(runtime, app_id, choice)
            runtime.config_store.update_settings(
                lambda settings, app_id=app_id, version=version: use_case.set_version(
                    settings,
                    app_id=app_id,
                    version=version,
                )
            )
        reload_runtime(runtime)
        return 0
    raise ValidationError(f"Subcomando versions desconocido: {action}")
