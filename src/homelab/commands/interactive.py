from __future__ import annotations

import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Callable

from .. import __version__
from ..atomic import atomic_write_json
from ..command_registry import command_spec
from ..errors import ConfigurationError, HomelabError, ValidationError
from ..importer import AccessMode as ImportAccessMode, ComposeAnalysis, ImportRequest, RiskLevel
from ..prompts import ConsolePrompt, PromptOption, PromptPort
from ..runtime import Runtime
from ..use_cases import ApplyRequest, DoctorRequest, OperationsRequest, PlanRequest
from .common import detect_network, ensure_admin, latest_for, parse_selection
from .configuration import configure_backup, configure_domains, configure_storage


# Kept as small compatibility DTOs for extensions that imported them.  The
# interactive flows no longer pass these objects to CLI handlers.
@dataclass(frozen=True, slots=True)
class DoctorArgs:
    mode: str


@dataclass(frozen=True, slots=True)
class AppsArgs:
    apps_action: str
    app_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VersionsArgs:
    versions_action: str
    app_id: str | None = None
    version: str | None = None


@dataclass(frozen=True, slots=True)
class DomainsArgs:
    configure: bool = False


@dataclass(frozen=True, slots=True)
class PlanArgs:
    save: str | None = None


@dataclass(frozen=True, slots=True)
class ApplyArgs:
    plan: str | None = None
    resume: str | None = None


@dataclass(frozen=True, slots=True)
class BackupArgs:
    app_id: str | None = None
    backup_init: bool = False


@dataclass(frozen=True, slots=True)
class RestoreArgs:
    app_id: str
    source: str
    verify_only: bool = False


@dataclass(frozen=True, slots=True)
class SelfArgs:
    self_action: str
    keep: int = 3


class GuidedStep(StrEnum):
    INITIAL_DIAGNOSIS = "diagnóstico inicial"
    ADMINISTRATION = "administración"
    NETWORK = "red"
    STORAGE = "almacenamiento"
    BACKUPS = "backups"
    APPLICATIONS = "aplicaciones"
    OPTIONAL_FEATURES = "funciones opcionales"
    VERSIONS = "versiones"
    DOMAINS = "dominios"
    REVIEW = "revisión del plan"
    APPLY = "aplicación"
    TIMERS = "temporizadores"
    FINAL_DIAGNOSIS = "diagnóstico final"


@dataclass(frozen=True, slots=True)
class GuidedState:
    completed: tuple[str, ...] = ()

    def to_mapping(self) -> dict[str, object]:
        return {"schema_version": 1, "completed": list(self.completed)}


def _ui_message(runtime: Runtime, method: str, message: str) -> None:
    output = getattr(runtime.ui, method, None) or getattr(runtime.ui, "print")
    output(message)


def _prompt(runtime: Runtime) -> PromptPort:
    configured = getattr(runtime, "prompt", None)
    if configured is not None:
        return configured
    return ConsolePrompt(input_func=input)


class InteractiveActions:
    """Input adapter that calls application use cases, never other CLI handlers."""

    def __init__(self, runtime: Runtime, prompt: PromptPort) -> None:
        self.runtime = runtime
        self.prompt = prompt
        self.last_plan = None

    @property
    def application(self):
        try:
            return self.runtime.application
        except AttributeError as exc:
            raise ConfigurationError(
                "El runtime interactivo no expone la fachada de aplicación"
            ) from exc

    def status(self) -> None:
        result = self.application.status.execute()
        self.runtime.ui.table(
            ["Elemento", "Estado"],
            (
                ("Configuración", "válida" if result.configuration_valid else "error"),
                ("Docker", "disponible" if result.docker_available else "no disponible"),
                ("NAS", "disponible" if result.nas_available else "no disponible"),
                ("Aplicaciones", len(result.applications)),
                ("Backups atrasados", len(result.overdue_backups)),
            ),
        )
        for warning in result.warnings:
            _ui_message(self.runtime, "warning", warning)

    def doctor(self, *, preflight: bool) -> None:
        result = self.application.doctor.execute(DoctorRequest(preflight=preflight))
        for finding in result.findings:
            method = "ok" if finding.level == "ok" else finding.level
            _ui_message(
                self.runtime,
                method,
                f"{finding.name}{': ' + finding.detail if finding.detail else ''}",
            )
        _ui_message(
            self.runtime,
            "info",
            f"Diagnóstico: {result.errors} errores y {result.warnings} avisos",
        )

    def administration(self) -> None:
        ensure_admin(self.runtime, self.prompt)

    def network(self) -> None:
        self.runtime.runner.run(
            [str(self.runtime.context.source_root / "system/configure-ip.sh")],
            capture=False,
            timeout=3600,
        )
        detect_network(self.runtime)

    def nas(self) -> None:
        self.runtime.runner.run(
            [str(self.runtime.context.source_root / "system/mount-nas.sh")],
            capture=False,
            timeout=3600,
        )

    def storage(self) -> None:
        configure_storage(self.runtime, self.prompt)

    def backup_configuration(self) -> None:
        configure_backup(self.runtime, self.prompt)

    def applications(self) -> None:
        if getattr(self.runtime.context, "non_interactive", False):
            raise ConfigurationError("La selección de aplicaciones requiere una terminal")
        active = sorted(
            self.runtime.catalog.active().values(),
            key=lambda item: (item.order, item.name.lower()),
        )
        installed = {item.app_id: item for item in self.runtime.state.installed_applications()}
        self.runtime.ui.table(
            ["Nº", "", "Aplicación", "Instalada", "Descripción"],
            (
                (
                    index,
                    "X" if self.runtime.settings.application(module.id).selected else " ",
                    module.name,
                    installed[module.id].version if module.id in installed else "",
                    module.description,
                )
                for index, module in enumerate(active, 1)
            ),
        )
        raw = self.prompt.text(
            "Escribe números o rangos (por ejemplo 1,3-5), A para todas, N para ninguna o Enter para mantener"
        )
        selection = parse_selection(raw, len(active))
        if selection is None:
            return
        result = self.application.applications.select_indexes(selection)
        _ui_message(
            self.runtime,
            "ok",
            "Perfecto. He guardado esta selección: " + (", ".join(result.selected_ids) or "ninguna aplicación"),
        )

    def optional_features(self) -> None:
        selected = self.application.catalog.selected_ids(self.runtime.settings)
        for app_id in selected:
            module = self.runtime.catalog.get(app_id)
            enabled = set(self.runtime.settings.application(app_id).features)
            for feature in module.security.optional_features:
                desired = self.prompt.confirm(
                    f"{module.name} ofrece la función opcional {feature}. ¿Quieres activarla?",
                    feature in enabled,
                )
                if desired != (feature in enabled):
                    self.application.applications.set_feature(
                        app_id,
                        feature,
                        enabled=desired,
                    )

    def versions(self) -> None:
        selected = self.application.catalog.selected_ids(self.runtime.settings)
        for app_id in selected:
            module = self.runtime.catalog.get(app_id)
            current = self.runtime.settings.application(app_id).version
            self.runtime.ui.print(
                f"\n{module.name}: tienes seleccionada {current}; la versión recomendada es {module.versions.recommended}"
            )
            raw = self.prompt.text(
                "Pulsa Enter para mantenerla, R para usar la recomendada, L para consultar la última, o escribe una versión"
            ).strip()
            if not raw:
                continue
            choice = raw.upper()
            version = (
                module.versions.recommended
                if choice == "R"
                else latest_for(self.runtime, app_id)
                if choice == "L"
                else raw
            )
            self.application.applications.set_version(app_id, version)

    def domains(self, *, configure: bool = True) -> None:
        if configure:
            configure_domains(self.runtime, self.prompt)
        result = self.application.domains.execute()
        _ui_message(
            self.runtime,
            "ok" if result.applied else "info",
            "Los nombres de acceso, certificados y Proxy Hosts están preparados" if result.applied else "Nginx Proxy Manager todavía no está instalado, así que no he cambiado los dominios",
        )

    def plan(self):
        result = self.application.plan.execute(PlanRequest())
        self.last_plan = result.plan
        self.runtime.ui.json(result.data)
        return result.plan

    def apply(self) -> None:
        plan = self.last_plan or self.application.plan.execute(PlanRequest()).plan
        result = self.application.apply.execute(ApplyRequest(plan=plan))
        _ui_message(
            self.runtime,
            "ok",
            f"Los cambios se han aplicado correctamente. Operación: {result.operation_id or 'no había cambios pendientes'}",
        )

    def pull(self) -> None:
        selected = self.application.lifecycle.pull()
        _ui_message(self.runtime, "ok", f"Imágenes preparadas: {', '.join(selected) or 'no había ninguna pendiente'}")

    def start(self) -> None:
        result = self.application.lifecycle.start()
        _ui_message(self.runtime, "ok", f"Aplicaciones iniciadas: {', '.join(result.started) or 'ninguna'}")
        if result.skipped_nas:
            _ui_message(self.runtime, "warning", f"No he iniciado estas aplicaciones porque necesitan el NAS: {', '.join(result.skipped_nas)}")

    def stop(self) -> None:
        stopped = self.application.lifecycle.stop()
        _ui_message(self.runtime, "ok", f"Aplicaciones detenidas: {', '.join(stopped) or 'ninguna'}")

    def backup(self) -> None:
        app_id = self.prompt.text("¿De qué aplicación quieres hacer backup? Déjalo vacío para hacerlas todas").strip() or None
        result = self.application.lifecycle.backup_apps(app_id)
        _ui_message(self.runtime, "ok", f"He creado {len(result.backups)} copia(s) de seguridad")

    def restore(self) -> None:
        app_id = self.prompt.text("¿Qué aplicación quieres restaurar?").strip()
        source = self.prompt.text("¿Dónde está la copia que quieres usar?").strip()
        if not app_id or not source:
            raise ValidationError("La restauración requiere aplicación y origen")
        verify_only = self.prompt.confirm("¿Quieres comprobar la copia sin restaurar nada?", False)
        if not verify_only and not self.prompt.confirm("Esto sustituirá los datos actuales. ¿Quieres continuar con la restauración?", False):
            return
        self.application.lifecycle.restore(app_id, source, verify_only=verify_only)
        _ui_message(self.runtime, "ok", "La copia es válida y no he cambiado ningún dato" if verify_only else "La copia se ha restaurado correctamente")

    def timers(self) -> None:
        result = self.application.runtime.install_timers()
        _ui_message(self.runtime, "ok", f"La automatización semanal ha quedado preparada en {result.installed_path}")

    def runtime_action(self) -> None:
        action = self.prompt.select(
            "¿Qué quieres hacer con la instalación permanente de NidoOps?",
            tuple(
                # Import locally to keep the adapter lightweight.
                __import__("homelab.prompts", fromlist=["PromptOption"]).PromptOption(value, label)
                for value, label in (
                    ("status", "Estado"),
                    ("install", "Instalar"),
                    ("update", "Actualizar"),
                    ("verify", "Verificar"),
                    ("rollback", "Revertir"),
                    ("prune", "Limpiar versiones"),
                )
            ),
            "status",
        )
        keep = 3
        if action == "prune":
            raw = self.prompt.text("Versiones que se conservarán", "3")
            try:
                keep = int(raw)
            except ValueError as exc:
                raise ValidationError("El número de versiones debe ser entero") from exc
        result = self.application.runtime.execute(action, keep=keep)
        if result.status is not None:
            self.runtime.ui.table(["Elemento", "Ruta"], result.status.items())
        else:
            _ui_message(self.runtime, "ok", f"Instalación permanente: {action} completado")

    def import_compose(self) -> None:
        source = self.prompt.text("Pega la URL HTTPS del Docker Compose, o escribe una ruta local").strip()
        if not source:
            raise ValidationError("Necesito una URL o una ruta para poder estudiar la aplicación")

        def review(analysis: ComposeAnalysis) -> None:
            self.runtime.ui.header("Esto es lo que he encontrado")
            self.runtime.ui.info(
                f"El archivo contiene {len(analysis.services)} servicios, "
                f"{len(analysis.storage)} carpetas persistentes y {len(analysis.ports)} puertos."
            )
            if analysis.findings:
                labels = {
                    RiskLevel.INFO: "Información",
                    RiskLevel.WARNING: "Conviene revisar",
                    RiskLevel.BLOCKER: "Necesita estudio manual",
                }
                self.runtime.ui.table(
                    ["Nivel", "Código", "Detalle"],
                    ((labels[item.level], item.code, item.title) for item in analysis.findings),
                )

        result = self.application.import_compose.execute(
            ImportRequest(source=source),
            prompt=self.prompt,
            notify=self.runtime.ui.info,
            review=review,
            dry_run=self.runtime.context.dry_run,
        )
        if self.runtime.context.dry_run:
            _ui_message(self.runtime, "ok", "El estudio ha terminado y no he escrito ningún archivo")
        else:
            _ui_message(self.runtime, "ok", f"He preparado el módulo en {result.module_path}")
            _ui_message(
                self.runtime,
                "info",
                "No he instalado ningún contenedor. Revisa IMPORT_REPORT.md antes de activarlo.",
            )

    def operations(self) -> None:
        result = self.application.operations.execute(OperationsRequest("list", limit=20))
        self.runtime.ui.table(
            ["ID", "Comando", "Estado", "Inicio", "Aplicación", "Paso"],
            (
                (
                    record.operation_id,
                    record.command,
                    record.status,
                    record.started_at,
                    record.current_app or "—",
                    record.current_step or "—",
                )
                for record in result.records
            ),
        )

    def catalog(self) -> None:
        rows = (
            (
                module.id,
                module.name,
                module.category,
                module.status,
                module.versions.recommended,
                module.description,
            )
            for module in sorted(
                self.runtime.catalog.modules.values(),
                key=lambda item: (item.order, item.name.lower()),
            )
        )
        self.runtime.ui.table(
            ["ID", "Aplicación", "Categoría", "Estado", "Recomendada", "Descripción"],
            rows,
        )

    def configuration(self) -> None:
        self.application.configuration_session.validate()
        _ui_message(self.runtime, "ok", "La configuración está bien y podemos continuar")


class GuidedInstaller:
    def __init__(self, runtime: Runtime, prompt: PromptPort | None = None) -> None:
        self.runtime = runtime
        self.prompt = prompt or _prompt(runtime)
        self.actions = InteractiveActions(runtime, self.prompt)
        paths = getattr(runtime.context, "paths", None)
        state_dir = getattr(paths, "state_dir", None)
        self.state_path = (state_dir / "guided-installation.json") if state_dir else None
        self.completed: list[str] = self._load_completed()

    def _load_completed(self) -> list[str]:
        if self.state_path is None or not self.state_path.exists():
            return []
        try:
            import json

            loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        values = loaded.get("completed", []) if isinstance(loaded, dict) else []
        return [str(item) for item in values] if isinstance(values, list) else []

    def _save(self) -> None:
        if self.state_path is not None:
            atomic_write_json(self.state_path, GuidedState(tuple(self.completed)).to_mapping())

    def _execute(self, step: GuidedStep, action: Callable[[], object]) -> None:
        if step.value in self.completed:
            _ui_message(self.runtime, "info", f"Ya estaba listo: {step.value}")
            return
        _ui_message(self.runtime, "info", f"Ahora vamos con {step.value} ({len(self.completed) + 1} de 13)")
        action()
        self.completed.append(step.value)
        self._save()

    def run(self) -> int:
        self.runtime.ui.header("Vamos a preparar tu NidoOps")
        if self.completed and not self.prompt.confirm(
            f"Veo que dejaste una instalación a medias ({len(self.completed)} pasos completados). ¿Quieres continuar donde lo dejaste?",
            True,
        ):
            self.completed.clear()
            if self.state_path is not None:
                self.state_path.unlink(missing_ok=True)

        self._execute(GuidedStep.INITIAL_DIAGNOSIS, lambda: self.actions.doctor(preflight=True))
        self._execute(GuidedStep.ADMINISTRATION, self.actions.administration)
        self._execute(
            GuidedStep.NETWORK,
            lambda: self.actions.network()
            if self.prompt.confirm("¿Quieres que revisemos ahora la IP fija del servidor?", True)
            else None,
        )
        self._execute(GuidedStep.STORAGE, self.actions.storage)
        self._execute(
            GuidedStep.BACKUPS,
            lambda: self.actions.backup_configuration()
            if self.prompt.confirm("¿Quieres preparar ahora las copias de seguridad?", True)
            else None,
        )
        self._execute(GuidedStep.APPLICATIONS, self.actions.applications)
        self._execute(GuidedStep.OPTIONAL_FEATURES, self.actions.optional_features)
        self._execute(GuidedStep.VERSIONS, self.actions.versions)
        self._execute(GuidedStep.DOMAINS, lambda: self.actions.domains(configure=True))
        self._execute(GuidedStep.REVIEW, self.actions.plan)
        self._execute(
            GuidedStep.APPLY,
            lambda: self.actions.apply()
            if self.prompt.confirm("Ya has visto el resumen. ¿Quieres aplicar estos cambios?", False)
            else None,
        )
        self._execute(
            GuidedStep.TIMERS,
            lambda: self.actions.timers()
            if self.prompt.confirm("¿Quieres activar las tareas automáticas semanales?", True)
            else None,
        )
        self._execute(GuidedStep.FINAL_DIAGNOSIS, lambda: self.actions.doctor(preflight=False))
        if self.state_path is not None:
            self.state_path.unlink(missing_ok=True)
        _ui_message(self.runtime, "ok", "Todo listo. La instalación guiada ha terminado correctamente")
        return 0


def cmd_guided(runtime: Runtime, _args: object) -> int:
    return GuidedInstaller(runtime).run()


@dataclass(frozen=True, slots=True)
class MenuAction:
    legacy_key: str
    command: str
    label: str
    invoke: Callable[[InteractiveActions], object]

    @property
    def category(self) -> str:
        spec = command_spec(self.command)
        return spec.category.value if spec else "otras"

    @property
    def description(self) -> str:
        spec = command_spec(self.command)
        return spec.description if spec else self.label


# Legacy numeric shortcuts remain accepted, but categories and descriptions are
# always resolved from the central CommandSpec registry.
_MENU_ACTIONS: tuple[MenuAction, ...] = (
    MenuAction("1", "doctor", "Diagnóstico previo", lambda a: a.doctor(preflight=True)),
    MenuAction("2", "ip", "Configurar IP fija", lambda a: a.network()),
    MenuAction("3", "storage", "Configurar almacenamiento/NAS", lambda a: a.storage()),
    MenuAction("4", "apps", "Seleccionar aplicaciones", lambda a: a.applications()),
    MenuAction("5", "versions", "Consultar y seleccionar versiones", lambda a: a.versions()),
    MenuAction("6", "domains", "Configurar dominios y certificados", lambda a: a.domains(configure=True)),
    MenuAction("7", "plan", "Mostrar plan", lambda a: a.plan()),
    MenuAction("8", "apply", "Aplicar o reanudar plan", lambda a: a.apply()),
    MenuAction("9", "start", "Arrancar aplicaciones", lambda a: a.start()),
    MenuAction("10", "stop", "Detener aplicaciones", lambda a: a.stop()),
    MenuAction("11", "pull", "Descargar imágenes", lambda a: a.pull()),
    MenuAction("12", "backup", "Ejecutar backup", lambda a: a.backup()),
    MenuAction("13", "timers", "Instalar o reparar temporizadores", lambda a: a.timers()),
    MenuAction("14", "doctor", "Diagnóstico completo", lambda a: a.doctor(preflight=False)),
    MenuAction("15", "catalog", "Catálogo", lambda a: a.catalog()),
    MenuAction("16", "backup", "Configurar backup", lambda a: a.backup_configuration()),
    MenuAction("17", "restore", "Restaurar", lambda a: a.restore()),
    MenuAction("18", "self", "Gestionar runtime permanente", lambda a: a.runtime_action()),
    MenuAction("19", "status", "Estado general", lambda a: a.status()),
    MenuAction("20", "operations", "Historial de operaciones", lambda a: a.operations()),
    MenuAction("21", "config", "Validar configuración", lambda a: a.configuration()),
    MenuAction("22", "nas", "Montar o revisar NAS", lambda a: a.nas()),
    MenuAction("23", "import-compose", "Incorporar una aplicación desde un Compose", lambda a: a.import_compose()),
)


def _run_action(runtime: Runtime, actions: InteractiveActions, action: MenuAction) -> None:
    _ui_message(runtime, "info", action.description)
    action.invoke(actions)


def _category_menu(
    runtime: Runtime,
    port: PromptPort,
    actions: InteractiveActions,
    category: str,
) -> None:
    available = [item for item in _MENU_ACTIONS if item.category == category]
    while True:
        runtime.ui.header(category.upper())
        for index, action in enumerate(available, start=1):
            runtime.ui.print(f" {index}) {action.label}")
        runtime.ui.print(" V) Volver")
        choice = port.text("Elige una opción").strip().upper()
        if choice == "V":
            return
        if choice.isdigit() and 1 <= int(choice) <= len(available):
            _run_action(runtime, actions, available[int(choice) - 1])
        else:
            _ui_message(runtime, "warning", "Opción no válida")


def main_menu(runtime: Runtime, prompt: PromptPort | None = None) -> int:
    port = prompt or _prompt(runtime)
    actions = InteractiveActions(runtime, port)
    legacy = {item.legacy_key: item for item in _MENU_ACTIONS}
    categories = tuple(dict.fromkeys(item.category for item in _MENU_ACTIONS))
    while True:
        runtime.ui.header(f"NidoOps {__version__}")
        runtime.ui.print("¿Qué te gustaría hacer?")
        for index, category in enumerate(categories, start=1):
            runtime.ui.print(f" C{index}) {category.capitalize()}")
        runtime.ui.print(" G) Preparar o revisar todo paso a paso\n Q) Salir")
        choice = port.text("Elige una opción").strip().upper()
        if choice == "Q":
            return 0
        try:
            if choice in {"A", "G"}:  # A remains as the historical shortcut.
                GuidedInstaller(runtime, port).run()
            elif choice in legacy:
                _run_action(runtime, actions, legacy[choice])
            elif (
                choice.startswith("C")
                and choice[1:].isdigit()
                and 1 <= int(choice[1:]) <= len(categories)
            ):
                _category_menu(runtime, port, actions, categories[int(choice[1:]) - 1])
            else:
                _ui_message(runtime, "warning", "Opción no válida")
        except HomelabError as exc:
            _ui_message(runtime, "error", str(exc))
        if sys.stdin.isatty():
            port.text("Pulsa Enter cuando quieras volver al menú")
