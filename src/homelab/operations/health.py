from __future__ import annotations

import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..catalog import Catalog
from ..db import StateStore
from ..errors import HealthcheckError
from ..services import DockerService
from .hooks import HookExecutor


class HealthChecker:
    def __init__(self, catalog: Catalog, docker: DockerService, hooks: HookExecutor, state: StateStore, config: dict[str, Any]) -> None:
        self.catalog = catalog
        self.docker = docker
        self.hooks = hooks
        self.state = state
        self.config = config

    def wait(self, app_id: str, app_dir: Path, version: str, storage_paths: dict[str, str]) -> None:
        module = self.catalog.get(app_id)
        strategy = str(module.health.get("strategy", "compose"))
        timeout = int(module.health.get("timeout", 600))
        started = time.monotonic()
        attempts = 0
        detail = ""
        while time.monotonic() - started <= timeout:
            attempts += 1
            try:
                if strategy == "hook":
                    self.hooks.run(app_id, "healthcheck", version=version, app_dir=app_dir, storage_paths=storage_paths, timeout=60)
                    status = True
                else:
                    status, detail = self._compose(app_dir)
                if status:
                    duration = int((time.monotonic() - started) * 1000)
                    self.state.record_health(app_id, strategy, "healthy", duration, attempts, detail)
                    return
            except Exception as exc:
                detail = str(exc)
            time.sleep(5)
        duration = int((time.monotonic() - started) * 1000)
        self.state.record_health(app_id, strategy, "unhealthy", duration, attempts, detail)
        raise HealthcheckError(f"{app_id} no quedó saludable en {timeout} segundos: {detail}")

    def _compose(self, app_dir: Path) -> tuple[bool, str]:
        states = self.docker.container_states(app_dir)
        if not states:
            return False, "No hay contenedores"
        pending: list[str] = []
        for item in states:
            if item["status"] in {"exited", "dead", "removing"} or item["health"] == "unhealthy":
                raise HealthcheckError(f"{item['name']}: {item['status']}/{item['health']}")
            if item["status"] != "running" or item["health"] not in {"healthy", "none"}:
                pending.append(f"{item['name']}={item['status']}/{item['health']}")
        return not pending, ", ".join(pending)
