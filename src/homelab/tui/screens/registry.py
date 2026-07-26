from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ScreenSpec:
    id: str
    title: str
    description: str
    destructive: bool = False


SCREENS = (
    ScreenSpec("status", "Estado", "Resumen general, salud y actualizaciones"),
    ScreenSpec("doctor", "Diagnóstico", "Comprobaciones detalladas y acciones sugeridas"),
    ScreenSpec("applications", "Aplicaciones", "Selección y funciones opcionales"),
    ScreenSpec("versions", "Versiones", "Versiones elegidas, recomendadas y disponibles"),
    ScreenSpec("plan", "Plan", "Revisión de cambios antes de aplicarlos"),
    ScreenSpec("operations", "Operaciones", "Historial, reanudación y rollback", True),
    ScreenSpec("backups", "Backups", "Creación, verificación y restauración", True),
    ScreenSpec("domains", "Dominios", "DNS, certificados y Proxy Hosts", True),
    ScreenSpec("runtime", "Runtime", "Instalación, verificación y reversión", True),
    ScreenSpec("configuration", "Configuración", "Revisión y cambios tipados"),
)

SCREEN_BY_ID = {screen.id: screen for screen in SCREENS}
