from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .catalog import Catalog
from .config import validate_config
from .context import AppContext
from .db import StateStore
from .runner import CommandRunner
from .services import DockerService
from .storage import StorageManager
from .versions import validate_lock


@dataclass(frozen=True, slots=True)
class Finding:
    level: str
    name: str
    detail: str


class Doctor:
    def __init__(
        self,
        context: AppContext,
        config: dict[str, Any],
        lock_data: dict[str, Any],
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

    def check(self, name: str, action: Callable[[], Any], *, warning: bool = False) -> Any:
        try:
            value = action()
            self.ok(name, str(value) if value not in (None, True) else "")
            return value
        except Exception as exc:
            (self.warning if warning else self.error)(name, str(exc))
            return None

    def run(self, *, preflight: bool = False) -> tuple[int, list[Finding]]:
        self.check("Configuración válida", lambda: validate_config(self.config))
        self.check("Lock de versiones válido", lambda: validate_lock(self.lock_data))
        self.check("Catálogo modular válido", self.catalog.validate_dependencies)
        quick = self.state.db.execute("PRAGMA quick_check").fetchone()[0]
        if quick == "ok":
            self.ok("Base de datos SQLite", "quick_check=ok")
        else:
            self.error("Base de datos SQLite", str(quick))
        route = self.runner.run(["ip", "-4", "route", "get", "1.1.1.1"], check=False)
        if route.returncode == 0:
            self.ok("Ruta IPv4", route.stdout.strip())
        else:
            self.error("Ruta IPv4", route.stderr.strip())
        iface = self.runner.run(["ip", "-4", "route", "show", "default"], check=False).stdout
        if iface:
            dynamic = self.runner.run(["ip", "-o", "-4", "addr", "show", "scope", "global"], check=False).stdout
            if " dynamic " in f" {dynamic} ":
                self.warning("IP fija", "La dirección principal aparece marcada como dinámica")
            else:
                self.ok("IP fija", "La dirección no aparece marcada como dinámica")
        nas_mount = self.config["storage"].get("nas_mount", "")
        if nas_mount:
            status = self.storage.nas_status()
            if status.available:
                self.ok("NAS", f"{status.mountpoint} ({status.filesystem})")
            else:
                self.error("NAS", status.detail)
        else:
            self.ok("Almacenamiento", "Modo local; no hay NAS configurado")
        local_root = Path(self.config["local_root"])
        self._space("Espacio local", local_root)
        backup_root = self.config["storage"].get("backup_root", "")
        if backup_root:
            try:
                self.storage.validate_backup_root(Path(backup_root), require_write=False)
                self._space("Espacio de backups", Path(backup_root), create=False)
            except Exception as exc:
                self.error("Destino de backups", str(exc))
        if self.docker.info_ok():
            self.ok("Docker Engine", "disponible")
            for app_id, installed in self.state.applications().items():
                if not installed or not installed.get("enabled") or app_id not in self.catalog.modules:
                    continue
                app_dir = local_root / app_id
                states = self.docker.container_states(app_dir)
                if states and all(item["status"] == "running" and item["health"] != "unhealthy" for item in states):
                    self.ok(f"Aplicación {app_id}", ", ".join(f"{x['name']}={x['status']}/{x['health']}" for x in states))
                else:
                    self.error(f"Aplicación {app_id}", json.dumps(states, ensure_ascii=False))
        else:
            self.warning("Docker Engine", "no instalado o no accesible")
        if not preflight:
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
            if self.config["backup"]["backend"] == "filesystem":
                self.warning("Cifrado de backups", "El backend filesystem no cifra ni deduplica; Restic es más seguro")
        errors = sum(item.level == "error" for item in self.findings)
        warnings = sum(item.level == "warning" for item in self.findings)
        return (1 if errors else 2 if warnings else 0), self.findings

    def _space(self, name: str, path: Path, *, create: bool = True) -> None:
        try:
            if create:
                path.mkdir(parents=True, exist_ok=True)
            elif not path.is_dir():
                raise FileNotFoundError(f"No existe {path}")
            usage = shutil.disk_usage(path)
            percent = usage.free / usage.total * 100 if usage.total else 0
            detail = f"{usage.free / 1024**3:.1f} GiB libres ({percent:.1f}%)"
            if percent < 10:
                self.warning(name, detail)
            else:
                self.ok(name, detail)
        except Exception as exc:
            self.error(name, str(exc))

    def _backup_freshness(self) -> None:
        threshold = datetime.now().astimezone() - timedelta(days=5)
        for app_id, installed in self.state.applications().items():
            if not installed or app_id not in self.catalog.modules or not self.catalog.get(app_id).backup.get("supported"):
                continue
            stamp = installed.get("last_backup")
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
