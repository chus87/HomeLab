from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from .catalog import Catalog
from .config import validate_config
from .context import AppContext
from .db import StateStore
from .errors import HomelabError
from .runner import CommandRunner
from .services import DockerService
from .storage import StorageManager
from .types import JsonObject
from .versions import validate_lock

FindingLevel = Literal["ok", "warning", "error"]


@dataclass(frozen=True, slots=True)
class Finding:
    level: FindingLevel
    name: str
    detail: str


class Doctor:
    def __init__(
        self,
        context: AppContext,
        config: JsonObject,
        lock_data: JsonObject,
        catalog: Catalog,
        state: StateStore,
        runner: CommandRunner,
        docker: DockerService,
        storage: StorageManager,
    ) -> None:
        self.context = context
        self.config = config
        self.lock_data = lock_data
        self.catalog = catalog
        self.state = state
        self.runner = runner
        self.docker = docker
        self.storage = storage
        self.findings: list[Finding] = []

    def ok(self, name: str, detail: str = "") -> None:
        self.findings.append(Finding("ok", name, detail))

    def warning(self, name: str, detail: str) -> None:
        self.findings.append(Finding("warning", name, detail))

    def error(self, name: str, detail: str) -> None:
        self.findings.append(Finding("error", name, detail))

    def check(
        self,
        name: str,
        action: Callable[[], object],
        *,
        warning: bool = False,
    ) -> object | None:
        """Aísla una comprobación de diagnóstico sin abortar las restantes."""
        try:
            value = action()
        except Exception as exc:  # Límite deliberado: el doctor debe continuar.
            (self.warning if warning else self.error)(name, str(exc))
            return None
        self.ok(name, str(value) if value not in (None, True) else "")
        return value

    def run(self, *, preflight: bool = False) -> tuple[int, list[Finding]]:
        self._check_core()
        self._check_network()
        self._check_storage()
        self._check_docker()
        if not preflight:
            self._check_operational_state()
        errors = sum(item.level == "error" for item in self.findings)
        warnings = sum(item.level == "warning" for item in self.findings)
        return (1 if errors else 2 if warnings else 0), self.findings

    def _check_core(self) -> None:
        self.check("Configuración válida", lambda: validate_config(self.config))
        self.check("Lock de versiones válido", lambda: validate_lock(self.lock_data))
        self.check("Catálogo modular válido", self.catalog.validate_dependencies)
        quick = self.state.db.execute("PRAGMA quick_check").fetchone()[0]
        if quick == "ok":
            self.ok("Base de datos SQLite", "quick_check=ok")
        else:
            self.error("Base de datos SQLite", str(quick))

    def _check_network(self) -> None:
        route = self.runner.run(["ip", "-4", "route", "get", "1.1.1.1"], check=False)
        if route.returncode == 0:
            self.ok("Ruta IPv4", route.stdout.strip())
        else:
            self.error("Ruta IPv4", route.stderr.strip())
        default_route = self.runner.run(
            ["ip", "-4", "route", "show", "default"], check=False
        ).stdout
        if not default_route:
            return
        addresses = self.runner.run(
            ["ip", "-o", "-4", "addr", "show", "scope", "global"], check=False
        ).stdout
        if " dynamic " in f" {addresses} ":
            self.warning("IP fija", "La dirección principal aparece marcada como dinámica")
        else:
            self.ok("IP fija", "La dirección no aparece marcada como dinámica")

    def _check_storage(self) -> None:
        storage = self.config["storage"]
        assert isinstance(storage, dict)
        nas_mount = storage.get("nas_mount", "")
        if nas_mount:
            status = self.storage.nas_status()
            if status.available:
                self.ok("NAS", f"{status.mountpoint} ({status.filesystem})")
            else:
                self.error("NAS", status.detail)
        else:
            self.ok("Almacenamiento", "Modo local; no hay NAS configurado")
        local_root = Path(str(self.config["local_root"]))
        self._space("Espacio local", local_root)
        backup_root = str(storage.get("backup_root", ""))
        if not backup_root:
            return
        try:
            self.storage.validate_backup_root(Path(backup_root), require_write=False)
        except (HomelabError, OSError, ValueError) as exc:
            self.error("Destino de backups", str(exc))
            return
        self._space("Espacio de backups", Path(backup_root), create=False)

    def _check_docker(self) -> None:
        if not self.docker.info_ok():
            self.warning("Docker Engine", "no instalado o no accesible")
            return
        self.ok("Docker Engine", "disponible")
        local_root = Path(str(self.config["local_root"]))
        for installed in self.state.installed_applications():
            app_id = installed.app_id
            if not installed.enabled or app_id not in self.catalog.modules:
                continue
            states = self.docker.container_state_models(local_root / app_id)
            if states and all(
                item.status == "running" and item.health != "unhealthy" for item in states
            ):
                detail = ", ".join(
                    f"{item.name}={item.status}/{item.health}" for item in states
                )
                self.ok(f"Aplicación {app_id}", detail)
            else:
                self.error(
                    f"Aplicación {app_id}",
                    json.dumps([item.to_mapping() for item in states], ensure_ascii=False),
                )

    def _check_operational_state(self) -> None:
        self._backup_freshness()
        self._timers()
        current = Path("/opt/homelab-installer/current")
        if current.is_symlink() and (current / "homelab").exists():
            self.ok("Runtime permanente", str(current.resolve()))
        else:
            self.warning("Runtime permanente", "No se ha instalado en /opt")
        if self.context.paths.credentials_file.is_file():
            self.ok("Credenciales exportadas", str(self.context.paths.credentials_file))
        else:
            self.warning("Credenciales exportadas", "No existe /home/credenciales.txt")
        backup = self.config["backup"]
        assert isinstance(backup, dict)
        if backup["backend"] == "filesystem":
            self.warning(
                "Cifrado de backups",
                "El backend filesystem no cifra ni deduplica; Restic es más seguro",
            )

    def _space(self, name: str, path: Path, *, create: bool = True) -> None:
        try:
            if create:
                path.mkdir(parents=True, exist_ok=True)
            elif not path.is_dir():
                raise FileNotFoundError(f"No existe {path}")
            usage = shutil.disk_usage(path)
        except OSError as exc:
            self.error(name, str(exc))
            return
        percent = usage.free / usage.total * 100 if usage.total else 0
        detail = f"{usage.free / 1024**3:.1f} GiB libres ({percent:.1f}%)"
        if percent < 10:
            self.warning(name, detail)
        else:
            self.ok(name, detail)

    def _backup_freshness(self) -> None:
        threshold = datetime.now().astimezone() - timedelta(days=5)
        for installed in self.state.installed_applications():
            app_id = installed.app_id
            if app_id not in self.catalog.modules or not self.catalog.get(app_id).backup.supported:
                continue
            stamp = installed.last_backup
            if not stamp:
                self.warning(f"Backup {app_id}", "No hay backup registrado")
                continue
            try:
                when = datetime.fromisoformat(stamp)
            except ValueError:
                self.warning(f"Backup {app_id}", f"Fecha no válida: {stamp}")
                continue
            if when < threshold:
                self.warning(f"Backup {app_id}", f"Último backup antiguo: {stamp}")
            else:
                self.ok(f"Backup {app_id}", stamp)

    def _timers(self) -> None:
        for unit in ("homelab-backup.timer", "homelab-system-update.timer"):
            result = self.runner.run(["systemctl", "is-enabled", unit], check=False)
            if result.returncode == 0:
                self.ok(unit, "habilitado")
            else:
                self.warning(unit, "no instalado o deshabilitado")
