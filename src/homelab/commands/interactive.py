from __future__ import annotations

import argparse
import sys

from .. import __version__
from ..errors import HomelabError
from ..runtime import Runtime
from .catalog import cmd_apps, cmd_catalog, cmd_versions
from .common import confirm, detect_network
from .configuration import configure_backup, configure_domains, cmd_storage
from .lifecycle import (
    cmd_apply, cmd_backup, cmd_doctor, cmd_domains, cmd_plan, cmd_pull, cmd_restore,
    cmd_self, cmd_start, cmd_stop, cmd_timers,
)


def cmd_guided(runtime: Runtime, _args: argparse.Namespace) -> int:
    runtime.ui.header("INSTALACIÓN GUIADA")
    cmd_doctor(runtime, argparse.Namespace(mode="preflight"))
    if confirm(runtime.context, "¿Revisar o configurar la IP fija?", True):
        runtime.runner.run([str(runtime.context.source_root / "system/configure-ip.sh")], capture=False, timeout=3600)
        detect_network(runtime)
    cmd_storage(runtime, argparse.Namespace())
    if confirm(runtime.context, "¿Configurar ahora el sistema de backups?", True):
        configure_backup(runtime)
    cmd_apps(runtime, argparse.Namespace(apps_action="select", app_ids=[]))
    cmd_versions(runtime, argparse.Namespace(versions_action="select", app_id=None, version=None))
    configure_domains(runtime)
    cmd_plan(runtime, argparse.Namespace())
    if confirm(runtime.context, "¿Aplicar el plan mostrado?", False):
        cmd_apply(runtime, argparse.Namespace())
        if confirm(runtime.context, "¿Instalar el comando permanente y tareas programadas?", True):
            cmd_timers(runtime, argparse.Namespace())
    return 0


def main_menu(runtime: Runtime) -> int:
    while True:
        runtime.ui.header(f"HOMELAB INSTALLER {__version__}")
        runtime.ui.print(
            """INSTALACIÓN
  1) Diagnóstico previo
  2) Configurar IP fija
  3) Configurar almacenamiento/NAS
  4) Seleccionar aplicaciones
  5) Consultar y seleccionar versiones
  6) Configurar dominios y certificados
  7) Mostrar plan
  8) Aplicar o reanudar plan

MANTENIMIENTO
  9) Arrancar aplicaciones
 10) Detener aplicaciones
 11) Descargar imágenes
 12) Ejecutar backup
 13) Instalar/reparar tareas programadas
 14) Diagnóstico completo
 15) Catálogo
 16) Configurar backup
 17) Restaurar
 18) Runtime permanente

 A) Instalación guiada
 Q) Salir"""
        )
        choice = input("Opción: ").strip().upper()
        if choice == "Q":
            return 0
        try:
            mapping = {
                "1": lambda: cmd_doctor(runtime, argparse.Namespace(mode="preflight")),
                "2": lambda: runtime.runner.run([str(runtime.context.source_root / "system/configure-ip.sh")], capture=False, timeout=3600),
                "3": lambda: cmd_storage(runtime, argparse.Namespace()),
                "4": lambda: cmd_apps(runtime, argparse.Namespace(apps_action="select", app_ids=[])),
                "5": lambda: cmd_versions(runtime, argparse.Namespace(versions_action="select", app_id=None, version=None)),
                "6": lambda: cmd_domains(runtime, argparse.Namespace(configure=True)),
                "7": lambda: cmd_plan(runtime, argparse.Namespace()),
                "8": lambda: cmd_apply(runtime, argparse.Namespace()),
                "9": lambda: cmd_start(runtime, argparse.Namespace()),
                "10": lambda: cmd_stop(runtime, argparse.Namespace()),
                "11": lambda: cmd_pull(runtime, argparse.Namespace()),
                "12": lambda: cmd_backup(runtime, argparse.Namespace(app_id=None)),
                "13": lambda: cmd_timers(runtime, argparse.Namespace()),
                "14": lambda: cmd_doctor(runtime, argparse.Namespace(mode="full")),
                "15": lambda: cmd_catalog(runtime, argparse.Namespace()),
                "16": lambda: configure_backup(runtime),
                "18": lambda: cmd_self(runtime, argparse.Namespace(self_action="status", keep=3)),
                "A": lambda: cmd_guided(runtime, argparse.Namespace()),
            }
            if choice == "17":
                app_id = input("Aplicación: ").strip()
                source = input("Ruta o snapshot: ").strip()
                cmd_restore(runtime, argparse.Namespace(app_id=app_id, source=source, verify_only=False))
            elif choice in mapping:
                mapping[choice]()
            else:
                runtime.ui.warning("Opción no válida")
        except HomelabError as exc:
            runtime.ui.error(str(exc))
        if sys.stdin.isatty():
            input("Pulsa Enter para continuar...")
