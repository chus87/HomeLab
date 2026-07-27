from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum


class CommandCategory(StrEnum):
    INSTALLATION = "instalación"
    CONFIGURATION = "configuración"
    APPLICATIONS = "aplicaciones"
    OPERATIONS = "operaciones"
    BACKUPS = "backups"
    DOMAINS = "dominios"
    DIAGNOSTICS = "diagnóstico"
    MAINTENANCE = "mantenimiento"
    RUNTIME = "instalación permanente"
    DEVELOPMENT = "desarrollo"
    INTERFACE = "interfaces"
    INTERNAL = "interno"


ParserConfigurator = Callable[[argparse.ArgumentParser], None]


@dataclass(frozen=True, slots=True)
class CommandSpec:
    name: str
    description: str
    category: CommandCategory
    configure_parser: ParserConfigurator
    handler: str | None = None
    aliases: tuple[str, ...] = ()
    interactive: bool = False
    destructive: bool = False
    requires_root: bool = False
    examples: tuple[str, ...] = ()
    exit_codes: tuple[int, ...] = (0, 1)
    hidden: bool = False

    @property
    def modifies_system(self) -> bool:
        return self.destructive

    @property
    def handler_name(self) -> str:
        """Stable dispatcher key declared by the command registry."""
        return self.handler or self.name


def _noop(_parser: argparse.ArgumentParser) -> None:
    return None


def _plan(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--save", metavar="PATH", help="Guarda el plan con sus precondiciones")


def _apply(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--plan", metavar="PATH", help="Aplica un plan guardado")
    parser.add_argument(
        "--resume",
        nargs="?",
        const="latest",
        metavar="OPERATION_ID",
        help="Reanuda una operación fallida",
    )


def _apps(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="apps_action", metavar="ACCIÓN")
    sub.add_parser("select", help="Selecciona aplicaciones interactivamente")
    sub.add_parser("list", help="Lista las aplicaciones del catálogo")
    sub.add_parser("enabled", help="Lista únicamente las aplicaciones activadas")
    for action in ("enable", "disable"):
        item = sub.add_parser(action, help=f"{action.capitalize()} aplicaciones")
        item.add_argument("app_ids", nargs="+", metavar="APP_ID")
    features = sub.add_parser("features", help="Lista las funciones opcionales de una aplicación")
    features.add_argument("app_id")
    feature = sub.add_parser("feature", help="Activa o desactiva una función opcional")
    feature.add_argument("app_id")
    feature.add_argument("feature")
    feature.add_argument("state", choices=["enable", "disable"])


def _versions(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="versions_action", metavar="ACCIÓN")
    for action, help_text in (
        ("list", "Lista las versiones seleccionadas"),
        ("check", "Consulta actualizaciones disponibles"),
        ("refresh", "Actualiza la caché de versiones"),
        ("select", "Selecciona versiones interactivamente"),
    ):
        sub.add_parser(action, help=help_text)
    set_parser = sub.add_parser("set", help="Fija la versión de una aplicación")
    set_parser.add_argument("app_id")
    set_parser.add_argument("version")


def _domains(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--configure", action="store_true", help="Configura dominios antes de reconciliar")


def _backup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("app_id", nargs="?", help="Aplicación concreta; por defecto, todas las activas")
    parser.add_argument(
        "--init",
        dest="backup_init",
        action="store_true",
        help="Inicializa explícitamente el repositorio Restic",
    )


def _restore(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("app_id")
    parser.add_argument("source")
    parser.add_argument("--verify-only", action="store_true", help="Verifica sin restaurar")


def _doctor(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("mode", nargs="?", choices=["preflight", "full"], default="full")


def _status(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=int, default=5, help="Número de operaciones recientes (predeterminado: 5)")


def _operations(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="operations_action", metavar="ACCIÓN")
    list_parser = sub.add_parser("list", help="Lista operaciones")
    list_parser.add_argument("--limit", type=int, default=20)
    list_parser.add_argument("--command", dest="operation_command")
    show = sub.add_parser("show", help="Muestra una operación")
    show.add_argument("operation_id")
    resume = sub.add_parser("resume", help="Reanuda una operación")
    resume.add_argument("operation_id", nargs="?", default="latest")
    rollback = sub.add_parser("rollback", help="Revierte una operación")
    rollback.add_argument("operation_id")


def _config(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="config_action", metavar="ACCIÓN")
    sub.add_parser("show", help="Muestra la configuración completa (alias heredado de list)")
    sub.add_parser("list", help="Muestra la configuración completa")
    get_parser = sub.add_parser("get", help="Lee un valor por ruta")
    get_parser.add_argument("key")
    sub.add_parser("validate", help="Valida la configuración")
    set_parser = sub.add_parser("set", help="Modifica un valor respetando su tipo real")
    set_parser.add_argument("key")
    set_parser.add_argument("value")
    set_parser.add_argument("--dry-run", action="store_true", dest="config_dry_run")
    unset_parser = sub.add_parser("unset", help="Restaura un valor a su valor predeterminado")
    unset_parser.add_argument("key")
    unset_parser.add_argument("--dry-run", action="store_true", dest="config_dry_run")
    diff_parser = sub.add_parser("diff", help="Compara con valores predeterminados o con otro fichero")
    diff_parser.add_argument("path", nargs="?")
    edit_parser = sub.add_parser("edit", help="Abre el fichero en $VISUAL o $EDITOR y valida el resultado")
    edit_parser.add_argument("--dry-run", action="store_true", dest="config_dry_run")
    export_parser = sub.add_parser("export", help="Exporta la configuración")
    export_parser.add_argument("path", nargs="?")
    import_parser = sub.add_parser("import", help="Importa y migra una configuración")
    import_parser.add_argument("path")
    import_parser.add_argument("--dry-run", action="store_true", dest="config_dry_run")


def _validate(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("suite", nargs="?", choices=["fast", "integration", "all"], default="all")


def _validate_app(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("app_id")


def _test_app(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("app_id")
    parser.add_argument("mode", nargs="?", choices=["local", "hybrid"], default="local")


def _scaffold(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("app_id")
    parser.add_argument("template", nargs="?", default="web-simple")
    parser.add_argument("--name")
    parser.add_argument("--description")
    parser.add_argument("--category", default="other")
    parser.add_argument("--homepage", default="https://example.invalid/")
    parser.add_argument("--image")
    parser.add_argument("--port", type=int)
    parser.add_argument("--repository", default="")
    parser.add_argument("--provider", choices=["static", "github_release", "github_tag"], default="static")
    parser.add_argument("--recommended", default="0.1.0")



def _import_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("source", help="URL HTTPS o ruta local del archivo Compose principal")
    parser.add_argument("--override", dest="import_overrides", action="append", default=[], help="Compose adicional; se aplica en el orden indicado")
    parser.add_argument("--profile", dest="import_profiles", action="append", default=[], help="Perfil de Compose que quieres activar")
    parser.add_argument("--files-dir", dest="import_files_dir", help="Carpeta con .env, configs, secrets, Dockerfile u otros archivos asociados")
    parser.add_argument("--app-id", dest="import_app_id")
    parser.add_argument("--name", dest="import_name")
    parser.add_argument("--description", dest="import_description")
    parser.add_argument("--category", dest="import_category", default="other")
    parser.add_argument("--homepage", dest="import_homepage")
    parser.add_argument("--access", dest="import_access", choices=["none", "lan", "public"])
    parser.add_argument("--proxy-service", dest="import_proxy_service")
    parser.add_argument("--proxy-port", dest="import_proxy_port", type=int)
    parser.add_argument("--storage", dest="import_storage", action="append", default=[], metavar="RECURSO=local|nas")
    parser.add_argument("--value", dest="import_value", action="append", default=[], metavar="VARIABLE=VALOR")
    parser.add_argument("--image-tag", dest="import_image_tag", action="append", default=[], metavar="SERVICIO=ETIQUETA")
    parser.add_argument("--accept-risk", dest="import_accept_risk", action="append", default=[], metavar="CÓDIGO")
    parser.add_argument("--risk-action", dest="import_risk_action", action="append", default=[], metavar="CÓDIGO=ACCIÓN")
    parser.add_argument("--risk-reason", dest="import_risk_reason", action="append", default=[], metavar="CÓDIGO=MOTIVO")
    parser.add_argument("--keep-port", dest="import_keep_port", action="append", default=[], metavar="SERVICIO:PUERTO/PROTOCOLO")
    parser.add_argument("--activate", dest="import_activate", action="store_true", help="Deja el módulo visible tras generarlo")
    parser.add_argument("--allow-http", dest="import_allow_http", action="store_true", help="Permite HTTP sin cifrar; no recomendado")
    parser.add_argument("--max-bytes", dest="import_max_bytes", type=int, default=2 * 1024 * 1024)
    parser.add_argument("--session", dest="import_session", help="Identificador de una sesión de importación")
    parser.add_argument("--resume", dest="import_resume", action="store_true", help="Continúa una sesión guardada")
    parser.add_argument("--refresh-source", dest="import_refresh", action="store_true", help="Ignora la caché y vuelve a descargar")
    parser.add_argument("--no-cache", dest="import_no_cache", action="store_true", help="No lee ni escribe la caché de importación")


def _import_compose(parser: argparse.ArgumentParser) -> None:
    _import_options(parser)


def _refresh_compose(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("refresh_app_id", help="Aplicación importada que quieres actualizar")
    _import_options(parser)

def _self(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="self_action", metavar="ACCIÓN")
    for action, description in (
        ("install", "Instala el runtime"),
        ("update", "Instala una nueva versión"),
        ("status", "Muestra la versión activa y anterior"),
        ("rollback", "Activa la versión anterior"),
        ("verify", "Verifica el runtime activo"),
    ):
        sub.add_parser(action, help=description)
    prune = sub.add_parser("prune", help="Elimina versiones antiguas")
    prune.add_argument("--keep", type=int, default=3)


def _internal(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("internal_action", choices=["nas-watch", "duckdns-update"])


def _autocomplete(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("shell", choices=["bash", "zsh", "fish"])


_COMMANDS: tuple[CommandSpec, ...] = (
    CommandSpec("menu", "Abre el menú interactivo por categorías", CommandCategory.INTERFACE, _noop, interactive=True, examples=("nidoops menu",)),
    CommandSpec("guided", "Ejecuta el asistente guiado de instalación", CommandCategory.INSTALLATION, _noop, interactive=True, destructive=True, examples=("nidoops guided",)),
    CommandSpec("status", "Resumen rápido del estado del sistema", CommandCategory.DIAGNOSTICS, _status, examples=("nidoops status", "nidoops --json status"), exit_codes=(0, 1, 2, 3, 4)),
    CommandSpec("doctor", "Revisa el sistema con detalle y explica cómo resolver cada problema", CommandCategory.DIAGNOSTICS, _doctor, examples=("nidoops doctor preflight", "nidoops doctor full"), exit_codes=(0, 1, 2, 3, 4)),
    CommandSpec("plan", "Te enseña qué va a cambiar antes de tocar el sistema", CommandCategory.OPERATIONS, _plan, examples=("nidoops plan", "nidoops plan --save plan.json")),
    CommandSpec("apply", "Aplica los cambios aprobados o continúa una operación interrumpida", CommandCategory.OPERATIONS, _apply, destructive=True, examples=("nidoops apply", "nidoops apply --resume latest"), exit_codes=(0, 1, 3, 5, 6, 8, 75)),
    CommandSpec("operations", "Consulta trabajos anteriores, continúa uno interrumpido o deshaz cambios", CommandCategory.OPERATIONS, _operations, destructive=True, examples=("nidoops operations list", "nidoops operations rollback OP_ID")),
    CommandSpec("apps", "Elige aplicaciones y activa solo las funciones que necesitas", CommandCategory.APPLICATIONS, _apps, destructive=True, examples=("nidoops apps list", "nidoops apps enable pihole")),
    CommandSpec("versions", "Consulta versiones y elige cuál quieres instalar", CommandCategory.APPLICATIONS, _versions, destructive=True, examples=("nidoops versions check", "nidoops versions set pihole 2026.01")),
    CommandSpec("catalog", "Muestra el catálogo validado", CommandCategory.APPLICATIONS, _noop, examples=("nidoops catalog", "nidoops --json catalog")),
    CommandSpec("storage", "Decide qué guardar en el SSD y qué guardar en el NAS", CommandCategory.CONFIGURATION, _noop, interactive=True, destructive=True, examples=("nidoops storage",)),
    CommandSpec("config", "Lee, valida, compara, importa y modifica configuración", CommandCategory.CONFIGURATION, _config, destructive=True, examples=("nidoops config get storage.mode", "nidoops config set storage.mode hybrid")),
    CommandSpec("ip", "Ejecuta el asistente de red", CommandCategory.CONFIGURATION, _noop, interactive=True, destructive=True, requires_root=True, examples=("nidoops ip",)),
    CommandSpec("nas", "Ejecuta el asistente de montaje NAS", CommandCategory.CONFIGURATION, _noop, interactive=True, destructive=True, requires_root=True, examples=("nidoops nas",)),
    CommandSpec("domains", "Prepara nombres locales, certificados y accesos mediante Nginx Proxy Manager", CommandCategory.DOMAINS, _domains, destructive=True, examples=("nidoops domains", "nidoops domains --configure")),
    CommandSpec("pull", "Descarga las imágenes seleccionadas", CommandCategory.MAINTENANCE, _noop, destructive=True, examples=("nidoops pull",)),
    CommandSpec("start", "Arranca las aplicaciones seleccionadas", CommandCategory.MAINTENANCE, _noop, destructive=True, examples=("nidoops start",)),
    CommandSpec("stop", "Detiene las aplicaciones instaladas", CommandCategory.MAINTENANCE, _noop, destructive=True, examples=("nidoops stop",)),
    CommandSpec("backup", "Crea copias de seguridad o prepara su destino", CommandCategory.BACKUPS, _backup, destructive=True, examples=("nidoops backup", "nidoops backup pihole")),
    CommandSpec("restore", "Comprueba una copia de seguridad o recupera tus datos", CommandCategory.BACKUPS, _restore, destructive=True, examples=("nidoops restore pihole /ruta/backup",)),
    CommandSpec("timers", "Activa las copias, actualizaciones y comprobaciones automáticas", CommandCategory.RUNTIME, _noop, destructive=True, requires_root=True, examples=("nidoops timers",)),
    CommandSpec("self", "Instala, comprueba o recupera la versión permanente de NidoOps", CommandCategory.RUNTIME, _self, aliases=("install-self",), destructive=True, requires_root=True, examples=("nidoops self status", "nidoops self rollback")),
    CommandSpec("tui", "Abre la interfaz avanzada opcional", CommandCategory.INTERFACE, _noop, interactive=True, examples=("nidoops tui",)),
    CommandSpec("autocomplete", "Genera autocompletado desde el registro de comandos", CommandCategory.INTERFACE, _autocomplete, examples=("nidoops autocomplete bash",)),
    CommandSpec("validate", "Ejecuta las validaciones del repositorio", CommandCategory.DEVELOPMENT, _validate, examples=("nidoops validate fast",)),
    CommandSpec("validate-app", "Valida un módulo de aplicación", CommandCategory.DEVELOPMENT, _validate_app, examples=("nidoops validate-app pihole",)),
    CommandSpec("test-app", "Prueba un módulo en un perfil simulado", CommandCategory.DEVELOPMENT, _test_app, examples=("nidoops test-app pihole local",)),
    CommandSpec("scaffold", "Crea un módulo desde una plantilla", CommandCategory.DEVELOPMENT, _scaffold, destructive=True, examples=("nidoops scaffold demo web-simple",)),
    CommandSpec("import-compose", "Estudia un Docker Compose externo y prepara una aplicación revisable, sin ejecutarla", CommandCategory.APPLICATIONS, _import_compose, aliases=("import-app",), interactive=True, destructive=True, examples=("nidoops import-compose https://ejemplo/compose.yaml", "nidoops import-compose ./compose.yaml --dry-run")),
    CommandSpec("refresh-compose", "Compara una nueva versión de un Compose importado y prepara un borrador de actualización", CommandCategory.APPLICATIONS, _refresh_compose, aliases=("refresh-app",), interactive=True, destructive=True, examples=("nidoops refresh-compose immich-custom https://ejemplo/compose.yaml",)),
    CommandSpec("docs", "Regenera la documentación derivada", CommandCategory.DEVELOPMENT, _noop, destructive=True, examples=("nidoops docs",)),
    CommandSpec("internal", "Acciones internas de systemd", CommandCategory.INTERNAL, _internal, destructive=True, requires_root=True, hidden=True),
)


def command_specs(*, include_hidden: bool = False) -> tuple[CommandSpec, ...]:
    return tuple(spec for spec in _COMMANDS if include_hidden or not spec.hidden)


def command_spec(name: str) -> CommandSpec | None:
    for spec in _COMMANDS:
        if name == spec.name or name in spec.aliases:
            return spec
    return None


def grouped_commands(*, include_hidden: bool = False) -> dict[CommandCategory, tuple[CommandSpec, ...]]:
    result: dict[CommandCategory, list[CommandSpec]] = {}
    for spec in command_specs(include_hidden=include_hidden):
        result.setdefault(spec.category, []).append(spec)
    return {category: tuple(items) for category, items in result.items()}


def _argument_documentation(spec: CommandSpec) -> tuple[str, ...]:
    parser = argparse.ArgumentParser(prog=f"nidoops {spec.name}", add_help=False)
    spec.configure_parser(parser)
    rows = [f"- Uso: `{parser.format_usage().removeprefix('usage: ').strip()}`."]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            choices = ", ".join(f"`{name}`" for name in action.choices)
            rows.append(f"- Subcomandos: {choices}.")
            continue
        label = ", ".join(f"`{item}`" for item in action.option_strings)
        if not label:
            label = f"`{action.dest}`"
        details = action.help or "Sin descripción adicional"
        if action.choices:
            details += "; valores: " + ", ".join(f"`{item}`" for item in action.choices)
        if action.default not in (None, False, argparse.SUPPRESS):
            details += f"; predeterminado: `{action.default}`"
        rows.append(f"- {label}: {details}.")
    return tuple(rows)


def render_command_reference(specs: Iterable[CommandSpec] | None = None) -> str:
    lines = [
        "# Referencia de comandos",
        "",
        "> Documento generado desde el registro tipado de comandos. No mantengas listas paralelas.",
        "",
        "## Opciones globales",
        "",
        "`--config`, `--non-interactive`, `--yes`, `--json`, `--json-lines`, `--dry-run`, ",
        "`--allow-insecure-permissions`, `--verbose` y `--version`.",
        "",
    ]
    selected = tuple(specs or command_specs())
    categories: dict[CommandCategory, list[CommandSpec]] = {}
    for spec in selected:
        categories.setdefault(spec.category, []).append(spec)
    for category, items in categories.items():
        lines.extend((f"## {category.value.capitalize()}", ""))
        for spec in items:
            lines.extend((f"### `nidoops {spec.name}`", "", spec.description, ""))
            lines.extend(_argument_documentation(spec))
            lines.append(f"- Modifica el sistema: {'sí' if spec.modifies_system else 'no'}.")
            lines.append(f"- Requiere privilegios elevados: {'sí' if spec.requires_root else 'no'}.")
            lines.append(f"- Códigos de salida: {', '.join(str(code) for code in spec.exit_codes)}.")
            if spec.aliases:
                lines.append(f"- Alias: {', '.join(f'`{alias}`' for alias in spec.aliases)}.")
            if spec.examples:
                lines.extend(("", "Ejemplos:", "", "```bash", *spec.examples, "```"))
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
