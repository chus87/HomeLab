from __future__ import annotations

import json
import os
import shutil
import socket
import tempfile
from pathlib import Path
from typing import Any

from ..catalog import Catalog
from ..config import ConfigStore
from ..context import AppContext
from ..db import StateStore
from ..errors import ConflictError, DockerError, HealthcheckError, RollbackError
from ..locks import file_lock
from ..models import ApplicationPlan, ExecutionPlan
from ..runner import CommandRunner
from ..services import CredentialExporter, DockerService, SecretStore
from ..storage import StorageManager
from ..versions import VersionLockStore, image_references
from .backup import BackupManager
from .health import HealthChecker
from .hooks import HookExecutor


class ApplicationExecutor:
    def __init__(
        self,
        context: AppContext,
        config_store: ConfigStore,
        config: dict[str, Any],
        catalog: Catalog,
        state: StateStore,
        version_lock: VersionLockStore,
        runner: CommandRunner,
        docker: DockerService,
        storage: StorageManager,
        hooks: HookExecutor,
        health: HealthChecker,
        backup: BackupManager,
        logger=None,
    ) -> None:
        self.context = context
        self.config_store = config_store
        self.config = config
        self.catalog = catalog
        self.state = state
        self.version_lock = version_lock
        self.runner = runner
        self.docker = docker
        self.storage = storage
        self.hooks = hooks
        self.health = health
        self.backup = backup
        self.logger = logger

    def ensure_runtime(self) -> None:
        if not self.docker.info_ok():
            script = self.context.source_root / "system/install-docker.sh"
            if self.context.non_interactive:
                self.runner.run([str(script)], timeout=3600)
            else:
                self.runner.run([str(script)], timeout=3600, capture=False)
        if not self.docker.info_ok():
            raise DockerError("Docker no está disponible después de la instalación")
        self.docker.ensure_network(self.config["network"]["proxy_name"], self.config["network"]["proxy_subnet"])

    def execute(self, plan: ExecutionPlan) -> None:
        self.ensure_runtime()
        operation_id = self.state.begin_operation("apply")
        try:
            for item in plan.applications:
                if item.action == "stop":
                    self.stop(item.app_id)
                    continue
                if item.action == "unchanged":
                    continue
                self.apply_one(operation_id, item)
            self.state.finish_operation(operation_id, "succeeded")
        except BaseException as exc:
            self.state.finish_operation(operation_id, "failed", error_type=type(exc).__name__, error_message=str(exc))
            raise

    def stop(self, app_id: str) -> None:
        app_dir = Path(self.config["local_root"]) / app_id
        if app_dir.exists():
            self.docker.compose(app_dir, ["stop"], check=False, timeout=600)
        self.state.set_application_enabled(app_id, False)

    def start(self, app_id: str) -> None:
        installed = self.state.application(app_id)
        if not installed:
            raise DockerError(f"{app_id} no está instalado")
        app_dir = Path(self.config["local_root"]) / app_id
        self.docker.compose(app_dir, ["up", "-d", "--remove-orphans"], timeout=1800)
        self.health.wait(app_id, app_dir, installed["version"], installed["storage_paths"])
        self.state.set_application_enabled(app_id, True)

    def pull(self, app_id: str, version: str) -> None:
        module = self.catalog.get(app_id)
        self.docker.pull_references(image_references(module, version))

    def _snapshot_project(self, app_dir: Path) -> Path:
        snapshot = Path(tempfile.mkdtemp(prefix=f"project-{app_dir.name}-", dir=self.context.paths.state_dir))
        for name in ("compose.yaml", "compose.lock.yaml", ".env", "module.json", "versions.json", "nginx-advanced.conf"):
            source = app_dir / name
            if source.is_file():
                shutil.copy2(source, snapshot / name)
        return snapshot

    @staticmethod
    def _restore_project(snapshot: Path, app_dir: Path) -> None:
        for name in ("compose.yaml", "compose.lock.yaml", ".env", "module.json", "versions.json", "nginx-advanced.conf"):
            destination = app_dir / name
            source = snapshot / name
            if source.is_file():
                shutil.copy2(source, destination)
            elif destination.exists():
                destination.unlink()

    def _check_ports(self, app_id: str) -> None:
        module = self.catalog.get(app_id)
        app_dir = Path(self.config["local_root"]) / app_id
        if self.docker.project_running(app_dir):
            return
        for item in module.host_ports:
            port = int(item.get("port", 0))
            protocol = str(item.get("protocol", "tcp"))
            if not port:
                continue
            sock_type = socket.SOCK_STREAM if protocol == "tcp" else socket.SOCK_DGRAM
            with socket.socket(socket.AF_INET, sock_type) as sock:
                sock.settimeout(0.2)
                try:
                    sock.bind(("0.0.0.0", port))
                except OSError as exc:
                    raise ConflictError(f"{app_id}: el puerto {protocol}/{port} ya está ocupado") from exc

    def _configure(self, app_id: str, version: str) -> tuple[Path, dict[str, str], bool]:
        module = self.catalog.get(app_id)
        app_dir = Path(self.config["local_root"]) / app_id
        app_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(module.compose_file, app_dir / "compose.yaml")
        advanced = module.module_dir / "nginx-advanced.conf"
        if advanced.is_file():
            shutil.copy2(advanced, app_dir / "nginx-advanced.conf")
        shutil.copy2(module.module_dir / "app.json", app_dir / "module.json")
        shutil.copy2(module.module_dir / "versions.json", app_dir / "versions.json")
        paths, uses_nas = self.storage.resolve_paths(app_id, self.catalog)
        self.storage.prepare_paths(app_id, self.catalog, paths)

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            item = data.setdefault("apps", {}).setdefault(app_id, {"selected": True})
            item["selected"] = True
            item["version"] = version
            item["storage_paths"] = paths
            item["uses_nas"] = uses_nas
            item.setdefault("access", module.proxy.default_access if module.proxy.enabled else "none")
            item.setdefault("domain", "")
            return data

        self.config = self.config_store.update(mutate)
        self.storage.config = self.config
        self.hooks.config = self.config
        self.backup.refresh_config(self.config)
        self.hooks.run(app_id, "configure", version=version, app_dir=app_dir, storage_paths=paths, timeout=300)
        env_path = app_dir / ".env"
        if not env_path.is_file():
            raise DockerError(f"{app_id}: configure no generó .env")
        os.chmod(env_path, 0o600)
        self.docker.compose_unlocked(app_dir, ["config"], timeout=120)
        return app_dir, paths, uses_nas

    def apply_one(self, operation_id: str, plan: ApplicationPlan) -> None:
        app_id = plan.app_id
        module = self.catalog.get(app_id)
        lock_path = self.context.paths.locks_dir / "apps" / f"{app_id}.lock"
        with file_lock(lock_path, timeout=30):
            installed = self.state.application(app_id)
            app_dir = Path(self.config["local_root"]) / app_id
            app_dir.mkdir(parents=True, exist_ok=True)
            project_snapshot = self._snapshot_project(app_dir)
            safety_backup: dict[str, Any] | None = None
            deployment_started = False
            try:
                self.state.step(operation_id, app_id, "precheck", "running")
                self._check_ports(app_id)
                self.state.step(operation_id, app_id, "precheck", "succeeded")
                if installed and plan.action in {"upgrade", "downgrade", "reconfigure"} and module.backup.get("supported"):
                    self.state.step(operation_id, app_id, "safety-backup", "running")
                    safety_backup = self.backup.create(app_id, reason=f"pre-{plan.action}", retention=False)
                    self.state.step(operation_id, app_id, "safety-backup", "succeeded", safety_backup["backup_id"])
                app_dir, storage_paths, uses_nas = self._configure(app_id, plan.target_version)
                self.state.step(operation_id, app_id, "configure", "succeeded")
                self.hooks.run(app_id, "pre_apply", version=plan.target_version, app_dir=app_dir, storage_paths=storage_paths)
                if plan.action == "install":
                    self.hooks.run(app_id, "pre_install", version=plan.target_version, app_dir=app_dir, storage_paths=storage_paths)
                elif plan.action in {"upgrade", "downgrade"}:
                    self.hooks.run(app_id, "pre_upgrade", version=plan.target_version, app_dir=app_dir, storage_paths=storage_paths)
                self.state.step(operation_id, app_id, "pull", "running")
                self.pull(app_id, plan.target_version)
                image_lock = self.docker.write_image_lock(app_dir)
                self.state.step(operation_id, app_id, "pull", "succeeded")
                self.state.step(operation_id, app_id, "deploy", "running")
                deployment_started = True
                self.docker.compose(app_dir, ["up", "-d", "--remove-orphans"], timeout=3600)
                self.state.step(operation_id, app_id, "deploy", "succeeded")
                self.state.step(operation_id, app_id, "healthcheck", "running")
                self.health.wait(app_id, app_dir, plan.target_version, storage_paths)
                self.state.step(operation_id, app_id, "healthcheck", "succeeded")
                if plan.action == "install":
                    self.hooks.run(app_id, "post_install", version=plan.target_version, app_dir=app_dir, storage_paths=storage_paths)
                elif plan.action in {"upgrade", "downgrade"}:
                    self.hooks.run(app_id, "post_upgrade", version=plan.target_version, app_dir=app_dir, storage_paths=storage_paths)
                self.hooks.run(app_id, "post_apply", version=plan.target_version, app_dir=app_dir, storage_paths=storage_paths)
                self.state.upsert_application(
                    app_id,
                    version=plan.target_version,
                    enabled=True,
                    uses_nas=uses_nas,
                    module_schema=int(module.raw["schema_version"]),
                    module_checksum=module.checksum,
                    storage_paths=storage_paths,
                    image_lock=image_lock,
                )
                self.version_lock.update_app(app_id, plan.target_version, module.checksum, image_lock)
                self.state.step(operation_id, app_id, "commit", "succeeded")
            except Exception as exc:
                self.state.step(operation_id, app_id, "rollback", "running", str(exc))
                try:
                    if deployment_started:
                        self.docker.compose(app_dir, ["down"], check=False, timeout=600)
                    self._restore_project(project_snapshot, app_dir)
                    if safety_backup and installed:
                        from .restore import RestoreManager
                        # Use the existing restore hook directly to avoid creating another safety backup.
                        materialized_root = Path(tempfile.mkdtemp(prefix=f"rollback-{app_id}-", dir=self.context.paths.state_dir))
                        try:
                            payload, snapshot_root = self.backup.materialize(safety_backup["path"], materialized_root)
                            self.hooks.run(
                                app_id,
                                "restore",
                                version=installed["version"],
                                app_dir=app_dir,
                                storage_paths=installed["storage_paths"],
                                timeout=86400,
                                restore_source=payload,
                                restore_snapshot_root=snapshot_root,
                            )
                        finally:
                            shutil.rmtree(materialized_root, ignore_errors=True)
                    if installed:
                        self.docker.compose(app_dir, ["up", "-d", "--remove-orphans"], check=False, timeout=1800)
                        self.health.wait(app_id, app_dir, installed["version"], installed["storage_paths"])
                    self.state.step(operation_id, app_id, "rollback", "succeeded")
                except Exception as rollback_exc:
                    self.state.step(operation_id, app_id, "rollback", "failed", str(rollback_exc))
                    raise RollbackError(f"Falló {app_id} y también su rollback: {rollback_exc}") from rollback_exc
                raise
            finally:
                shutil.rmtree(project_snapshot, ignore_errors=True)
