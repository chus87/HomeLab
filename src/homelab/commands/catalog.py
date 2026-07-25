from __future__ import annotations

import argparse

from ..types import JsonObject

from ..errors import ConfigurationError, ValidationError
from ..runtime import Runtime
from .common import latest_for, parse_selection, reload_runtime, selected_ids


def cmd_catalog(runtime: Runtime, _args: argparse.Namespace) -> int:
    rows = [
        (module.id, module.name, module.category, module.status, module.versions.recommended, module.description)
        for module in sorted(runtime.catalog.modules.values(), key=lambda item: (item.order, item.name.lower()))
    ]
    if runtime.context.output_json:
        runtime.ui.json([{"id": row[0], "name": row[1], "category": row[2], "status": row[3], "recommended": row[4], "description": row[5]} for row in rows])
    else:
        runtime.ui.table(["ID", "Aplicación", "Categoría", "Estado", "Recomendada", "Descripción"], rows)
    return 0


def _active_apps(runtime: Runtime):
    return sorted(
        runtime.catalog.active().values(),
        key=lambda item: (item.order, item.name.lower()),
    )


def _list_apps(runtime: Runtime, _args: argparse.Namespace) -> int:
    installed = runtime.state.applications()
    rows = []
    for module in _active_apps(runtime):
        item = runtime.config["apps"][module.id]
        installed_item = installed.get(module.id)
        rows.append(
            (
                module.id,
                "sí" if item["selected"] else "no",
                installed_item.get("version", "—") if installed_item else "—",
                module.name,
            )
        )
    runtime.ui.table(["ID", "Seleccionada", "Instalada", "Aplicación"], rows)
    return 0


def _list_enabled_apps(runtime: Runtime, _args: argparse.Namespace) -> int:
    for app_id in selected_ids(runtime):
        runtime.ui.print(app_id)
    return 0


def _show_app_features(runtime: Runtime, args: argparse.Namespace) -> int:
    module = runtime.catalog.get(args.app_id)
    supported = tuple(str(item) for item in module.security.get("optional_features", []))
    enabled = set(runtime.config["apps"][module.id].get("features", []))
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
    module = runtime.catalog.get(args.app_id)
    supported = set(str(item) for item in module.security.get("optional_features", []))
    if args.feature not in supported:
        raise ValidationError(f"{module.id}: función no soportada: {args.feature}")
    enable = args.state == "enable"

    def mutate_feature(data: JsonObject) -> JsonObject:
        app_config = data["apps"][module.id]
        assert isinstance(app_config, dict)
        features = set(app_config.get("features", []))
        if enable:
            features.add(args.feature)
        else:
            features.discard(args.feature)
        app_config["features"] = sorted(features)
        return data

    runtime.config_store.update(mutate_feature)
    reload_runtime(runtime)
    state = "activada" if enable else "desactivada"
    runtime.ui.ok(
        f"{module.id}/{args.feature}: {state}. Ejecuta homelab plan y homelab apply."
    )
    return 0


def _set_apps_enabled(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.apps_action
    if not args.app_ids:
        raise ValidationError(f"apps {action} necesita una aplicación")
    selected = action == "enable"

    def mutate(data: JsonObject) -> JsonObject:
        apps = data["apps"]
        assert isinstance(apps, dict)
        for app_id in args.app_ids:
            runtime.catalog.get(app_id)
            app_config = apps[app_id]
            assert isinstance(app_config, dict)
            app_config["selected"] = selected
        if selected:
            closure = runtime.catalog.closure(
                app_id
                for app_id, item in apps.items()
                if isinstance(item, dict) and item.get("selected")
            )
            for app_id in closure:
                app_config = apps[app_id]
                assert isinstance(app_config, dict)
                app_config["selected"] = True
        return data

    runtime.config_store.update(mutate)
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
    installed = runtime.state.applications()
    rows = []
    for index, module in enumerate(active, 1):
        item = runtime.config["apps"][module.id]
        installed_item = installed.get(module.id)
        rows.append(
            (
                index,
                "X" if item["selected"] else " ",
                module.name,
                installed_item.get("version", "") if installed_item else "",
                module.description,
            )
        )
    runtime.ui.table(["Nº", "", "Aplicación", "Instalada", "Descripción"], rows)
    choice = input("Números/rangos (1,3-5), A=todas, N=ninguna, Enter=mantener: ")
    selection = parse_selection(choice, len(active))
    if selection is None:
        return 0

    def mutate(data: JsonObject) -> JsonObject:
        apps = data["apps"]
        assert isinstance(apps, dict)
        for index, module in enumerate(active, 1):
            app_config = apps[module.id]
            assert isinstance(app_config, dict)
            app_config["selected"] = index in selection
        closure = runtime.catalog.closure(
            app_id
            for app_id, item in apps.items()
            if isinstance(item, dict) and item.get("selected")
        )
        for app_id in closure:
            app_config = apps[app_id]
            assert isinstance(app_config, dict)
            app_config["selected"] = True
        return data

    runtime.config_store.update(mutate)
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


def cmd_versions(runtime: Runtime, args: argparse.Namespace) -> int:
    action = args.versions_action or "list"
    apps = selected_ids(runtime) or list(runtime.catalog.active())
    if action in {"list", "check", "refresh"}:
        rows = []
        for app_id in apps:
            module = runtime.catalog.get(app_id)
            installed = runtime.state.application(app_id)
            selected = runtime.version_lock.selected(app_id, runtime.catalog, runtime.config)
            latest = "—"
            if action in {"check", "refresh"}:
                try:
                    latest = latest_for(runtime, app_id)
                except Exception as exc:
                    latest = f"ERROR: {exc}"
            rows.append((app_id, installed["version"] if installed else "—", module.versions.recommended, selected, latest))
        runtime.ui.table(["Aplicación", "Instalada", "Recomendada", "Seleccionada", "Última"], rows)
        return 0
    if action == "set":
        app_id = args.app_id
        choice = args.version
        module = runtime.catalog.get(app_id)
        version = module.versions.recommended if choice == "recommended" else latest_for(runtime, app_id) if choice == "latest" else choice

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            data["apps"][app_id]["version"] = version
            return data

        runtime.config_store.update(mutate)
        reload_runtime(runtime)
        runtime.ui.ok(f"{app_id}: versión seleccionada {version}")
        return 0
    if action == "select":
        if runtime.context.non_interactive:
            raise ConfigurationError("versions select requiere una terminal")
        for app_id in selected_ids(runtime):
            module = runtime.catalog.get(app_id)
            current = runtime.version_lock.selected(app_id, runtime.catalog, runtime.config)
            runtime.ui.print(f"\n{module.name}: actual={current}, recomendada={module.versions.recommended}")
            value = input("Enter=mantener, R=recomendada, L=última, o escribe versión: ").strip()
            if not value:
                continue
            if value.upper() == "R":
                version = module.versions.recommended
            elif value.upper() == "L":
                version = latest_for(runtime, app_id)
            else:
                version = value

            def mutate(data: dict[str, Any], app_id=app_id, version=version) -> dict[str, Any]:
                data["apps"][app_id]["version"] = version
                return data

            runtime.config_store.update(mutate)
        reload_runtime(runtime)
        return 0
    raise ValidationError(f"Subcomando versions desconocido: {action}")
