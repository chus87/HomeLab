from __future__ import annotations

from typing import TYPE_CHECKING

from ..errors import MissingDependencyError
from .controller import TuiController

if TYPE_CHECKING:
    from ..runtime import Runtime


def run_tui(runtime: Runtime) -> int:
    try:
        from textual.app import App, ComposeResult
        from textual.containers import Horizontal, VerticalScroll
        from textual.widgets import Footer, Header, Label, ListItem, ListView, Static
    except ImportError as exc:
        raise MissingDependencyError(
            "La TUI es opcional. Instálala con `pip install 'homelab-installer[tui]'`.",
            suggested_command="pip install 'homelab-installer[tui]'",
        ) from exc

    controller = TuiController(runtime.application)

    class HomelabTui(App[None]):
        CSS = """
        #navigation { width: 30; border: solid $primary; }
        #content { width: 1fr; padding: 1 2; }
        ListView { height: 1fr; }
        """
        BINDINGS = [("q", "quit", "Salir"), ("r", "refresh_status", "Actualizar")]

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with Horizontal():
                yield ListView(
                    *(ListItem(Label(name.capitalize()), id=f"nav-{name}") for name in controller.screens),
                    id="navigation",
                )
                with VerticalScroll(id="content"):
                    yield Static("Cargando estado…", id="summary")
            yield Footer()

        def on_mount(self) -> None:
            self.title = "HomeLab"
            self.sub_title = "Administración reutilizando la capa de aplicación"
            self.action_refresh_status()

        def on_list_view_selected(self, event: ListView.Selected) -> None:
            if event.item.id and event.item.id.startswith("nav-"):
                screen = event.item.id.removeprefix("nav-")
                controller.navigate(screen)
                self.query_one("#summary", Static).update(
                    f"Pantalla: {screen}\n\nLas acciones usan los mismos casos de uso que la CLI."
                )

        def action_refresh_status(self) -> None:
            try:
                status = controller.load_status()
                lines = [
                    "Estado general",
                    "",
                    f"Configuración: {'válida' if status.configuration_valid else 'error'}",
                    f"Docker: {'disponible' if status.docker_available else 'no disponible'}",
                    f"NAS: {'disponible' if status.nas_available else 'no disponible'}",
                    f"Aplicaciones instaladas: {len(status.applications)}",
                    f"Backups atrasados: {len(status.overdue_backups)}",
                    f"Operaciones pendientes/interrumpidas: {len(status.interrupted_operations)}",
                ]
                self.query_one("#summary", Static).update("\n".join(lines))
            except Exception as exc:  # Textual must keep the event loop alive.
                self.query_one("#summary", Static).update(f"Error al cargar el estado: {exc}")

    HomelabTui().run()
    return 0
