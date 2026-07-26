from __future__ import annotations

from pathlib import Path

from ..catalog import Catalog
from ..context import AppContext
from ..db import StateStore
from ..errors import HomelabError, LockError
from ..locks import file_lock
from ..services import DockerService
from ..storage import StorageManager
from ..types import JsonObject
from .health import HealthChecker


class NasWatcher:
    def __init__(
        self,
        context: AppContext,
        config: JsonObject,
        catalog: Catalog,
        state: StateStore,
        docker: DockerService,
        storage: StorageManager,
        health: HealthChecker,
        logger=None,
    ) -> None:
        self.context = context
        self.config = config
        self.catalog = catalog
        self.state = state
        self.docker = docker
        self.storage = storage
        self.health = health
        self.logger = logger

    def check(self) -> None:
        if not self.config["storage"].get("nas_mount"):
            return
        lock = self.context.paths.locks_dir / "maintenance.lock"
        try:
            with file_lock(lock, timeout=0):
                self._check_locked()
        except LockError:
            return

    def _check_locked(self) -> None:
        status = self.storage.nas_status()
        previous = self.state.nas_record()
        candidate = self.state.get_metadata("nas_candidate", "")
        count = int(self.state.get_metadata("nas_candidate_count", "0") or 0)
        current_text = "1" if status.available else "0"
        if candidate != current_text:
            self.state.set_metadata("nas_candidate", current_text)
            self.state.set_metadata("nas_candidate_count", "1")
            return
        count += 1
        self.state.set_metadata("nas_candidate_count", str(count))
        if count < 2:
            return
        installed = {item.app_id: item for item in self.state.installed_applications()}
        affected = [
            app_id
            for app_id, item in installed.items()
            if item.enabled and item.uses_nas and app_id in self.catalog.modules
        ]
        order = self.catalog.topological_order(affected) if affected else []
        if not status.available:
            stopped = list(previous.stopped_apps)
            for app_id in reversed(order):
                app_dir = Path(self.config["local_root"]) / app_id
                if self.docker.project_running(app_dir):
                    self.docker.compose(app_dir, ["stop"], check=False, timeout=600)
                    if app_id not in stopped:
                        stopped.append(app_id)
            self.state.update_nas(False, stopped, status.detail)
            return
        remaining: list[str] = []
        for app_id in (
            self.catalog.topological_order(previous.stopped_apps)
            if previous.stopped_apps
            else []
        ):
            item = installed.get(app_id)
            if not item or not item.enabled:
                continue
            app_dir = Path(self.config["local_root"]) / app_id
            try:
                self.docker.compose(app_dir, ["up", "-d", "--remove-orphans"], timeout=1800)
                self.health.wait(app_id, app_dir, item.version, dict(item.storage_paths))
            except (HomelabError, OSError) as exc:
                remaining.append(app_id)
                if self.logger is not None:
                    self.logger.warning("No se pudo reanudar %s tras recuperar el NAS: %s", app_id, exc)
        self.state.update_nas(True, remaining, status.detail)
