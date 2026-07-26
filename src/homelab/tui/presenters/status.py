from __future__ import annotations

from ...use_cases.status import StatusResult


class StatusTextPresenter:
    def render(self, status: StatusResult) -> str:
        return "\n".join(
            (
                "Estado general",
                "",
                f"Configuración: {'válida' if status.configuration_valid else 'error'}",
                f"Docker: {'disponible' if status.docker_available else 'no disponible'}",
                f"NAS: {'disponible' if status.nas_available else 'no disponible'}",
                f"Aplicaciones instaladas: {len(status.applications)}",
                f"Backups atrasados: {len(status.overdue_backups)}",
                f"Operaciones pendientes/interrumpidas: {len(status.interrupted_operations)}",
            )
        )
