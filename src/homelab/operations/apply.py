from __future__ import annotations

import os
import shutil
import socket
import tempfile
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..catalog import Catalog
from ..context import AppContext
from ..errors import ConflictError, DockerError, RollbackError
from ..locks import file_lock
from ..models import ApplicationPlan, ExecutionPlan
from ..models.application import deployment_checksum
from ..paths import ensure_not_symlink
from ..planning.planner import compute_plan_preconditions
from ..ports import (
    ApplyBackup,
    ApplyHealth,
    ApplyHooks,
    ApplyServiceFactory,
    ApplyStorage,
    ConfigurationRepository,
    ContainerRuntime,
    OperationRepository,
)
from ..runner import CommandRunner
from ..storage import StorageManager
from ..versions import VersionLockStore, image_references
from .backup import BackupManager
from .health import HealthChecker
from .hooks import HookExecutor

@dataclass(slots=True)
class _ApplyTransaction:
    operation_id: str
    plan: ApplicationPlan
    installed: dict[str, Any] | None
    config_snapshot: dict[str, Any]
    lock_snapshot: dict[str, Any]
    secret_snapshot: tuple[Path, bytes | None]
    app_dir: Path
    app_dir_existed: bool
    project_snapshot: Path
    safety_backup: dict[str, Any] | None = None
    deployment_started: bool = False
    storage_existence: dict[str, bool] = field(default_factory=dict)
    storage_paths: dict[str, str] = field(default_factory=dict)
    uses_nas: bool = False
    image_lock: list[dict[str, str]] = field(default_factory=list)


_MANAGED_PROJECT_ITEMS = (
    "compose.yaml",
    "compose.lock.yaml",
    "compose.features.yaml",
    ".env",
    ".secrets",
    "module.json",
    "versions.json",
    "nginx-advanced.conf",
)


class ApplicationExecutor:
    def __init__(
        self,
        context: AppContext,
        config_store: ConfigurationRepository,
        config: dict[str, Any],
        catalog: Catalog,
        state: OperationRepository,
        version_lock: VersionLockStore,
        runner: CommandRunner,
        docker: ContainerRuntime,
        storage: ApplyStorage,
        hooks: ApplyHooks,
        health: ApplyHealth,
        backup: ApplyBackup,
        logger=None,
        *,
        service_factory: ApplyServiceFactory | None = None,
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
        self._service_factory = service_factory or self._build_default_services

    def _build_default_services(
        self, config: dict[str, Any]
    ) -> tuple[ApplyStorage, ApplyHooks, ApplyHealth, ApplyBackup]:
        snapshot = deepcopy(config)
        storage = StorageManager(self.context, deepcopy(snapshot), self.runner, self.logger)
        hooks = HookExecutor(self.context, deepcopy(snapshot), self.catalog, self.runner, self.logger)
        health = HealthChecker(self.catalog, self.docker, hooks, self.state, deepcopy(snapshot))
        backup = BackupManager(
            self.context,
            deepcopy(snapshot),
            self.catalog,
            self.state,
            hooks,
            self.docker,
            self.runner,
            storage,
            self.logger,
        )
        return storage, hooks, health, backup

    def _reload_services(self, config: dict[str, Any]) -> None:
        """Reconstruye conjuntamente los servicios ligados a configuración."""
        snapshot = deepcopy(config)
        storage, hooks, health, backup = self._service_factory(snapshot)
        self.config = snapshot
        self.storage = storage
        self.hooks = hooks
        self.health = health
        self.backup = backup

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

    def _validate_plan(self, plan: ExecutionPlan) -> None:
        if plan.preconditions is None:
            return
        current = compute_plan_preconditions(self.catalog, self.config, self.state, self.version_lock)
        changed = plan.preconditions.changed_fields(current)
        if changed:
            raise ConflictError(
                "El plan está obsoleto; han cambiado: " + ", ".join(changed) + ". Genera un plan nuevo."
            )

    def execute(
        self,
        plan: ExecutionPlan,
        *,
        parent_operation_id: str | None = None,
        retry_of: str | None = None,
    ) -> str:
        self._validate_plan(plan)
        self.ensure_runtime()
        if plan.preconditions is not None or plan.plan_id:
            operation_id = self.state.begin_operation(
                "apply",
                plan=plan.as_dict(),
                parent_operation_id=parent_operation_id,
                retry_of=retry_of,
            )
        else:
            # Compatibilidad con repositorios de estado de terceros y pruebas antiguas.
            operation_id = self.state.begin_operation("apply")
        completed_changes = 0
        try:
            for item in plan.applications:
                if item.action == "stop":
                    self.state.step(operation_id, item.app_id, "stop", "running")
                    self.stop(item.app_id)
                    self.state.step(operation_id, item.app_id, "stop", "succeeded")
                    completed_changes += 1
                    continue
                if item.action == "unchanged":
                    self.state.step(operation_id, item.app_id, "apply", "skipped", "Sin cambios")
                    continue
                self.apply_one(operation_id, item)
                completed_changes += 1
            self.state.finish_operation(operation_id, "succeeded")
            return operation_id
        except BaseException as exc:
            status = "partially_succeeded" if completed_changes else "failed"
            rollback_status = "failed" if isinstance(exc, RollbackError) else "succeeded"
            self.state.finish_operation(
                operation_id,
                status,
                error_type=type(exc).__name__,
                error_message=str(exc),
                rollback_status=rollback_status,
            )
            raise

    def stop(self, app_id: str) -> None:
        app_dir = Path(self.config["local_root"]) / app_id
        if app_dir.exists():
            result = self.docker.compose(app_dir, ["stop"], check=False, timeout=600)
            if result.returncode != 0:
                raise DockerError(f"No se pudo detener {app_id}: {result.stderr.strip()}")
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
        if app_dir.is_symlink():
            raise DockerError(f"{app_dir.name}: el directorio de aplicación no puede ser un enlace simbólico")
        snapshot = Path(tempfile.mkdtemp(prefix=f"project-{app_dir.name}-", dir=self.context.paths.state_dir))
        try:
            for name in _MANAGED_PROJECT_ITEMS:
                source = app_dir / name
                destination = snapshot / name
                if source.is_symlink():
                    raise DockerError(f"{app_dir.name}: se rechaza el enlace simbólico gestionado {source}")
                if source.is_file():
                    shutil.copy2(source, destination)
                elif source.is_dir():
                    shutil.copytree(source, destination)
            return snapshot
        except BaseException:
            shutil.rmtree(snapshot, ignore_errors=True)
            raise

    @staticmethod
    def _restore_project(snapshot: Path, app_dir: Path, app_dir_existed: bool) -> None:
        if app_dir.is_symlink():
            raise RollbackError(f"{app_dir.name}: se rechaza restaurar sobre un enlace simbólico")
        app_dir.mkdir(parents=True, exist_ok=True)
        for name in _MANAGED_PROJECT_ITEMS:
            destination = app_dir / name
            source = snapshot / name
            if destination.is_symlink():
                destination.unlink()
            elif destination.is_dir():
                shutil.rmtree(destination)
            elif destination.exists():
                destination.unlink()
            if source.is_file():
                shutil.copy2(source, destination)
            elif source.is_dir():
                shutil.copytree(source, destination)
        if not app_dir_existed:
            for directory in sorted(
                (item for item in app_dir.rglob("*") if item.is_dir() and not item.is_symlink()),
                key=lambda item: len(item.parts),
                reverse=True,
            ):
                try:
                    directory.rmdir()
                except OSError:
                    pass
            try:
                app_dir.rmdir()
            except OSError:
                pass

    def _secret_snapshot(self, app_id: str) -> tuple[Path, bytes | None]:
        path = self.context.paths.secrets_dir / f"{app_id}.env"
        if path.is_symlink():
            raise DockerError(f"{app_id}: se rechaza el secreto enlazado {path}")
        return path, path.read_bytes() if path.is_file() else None

    @staticmethod
    def _restore_secret(path: Path, content: bytes | None) -> None:
        ensure_not_symlink(path, label="secreto")
        if content is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp, 0o600)
            os.replace(temp, path)
            directory_fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            temp.unlink(missing_ok=True)

    def _trusted_storage_path(self, path: Path) -> Path:
        candidate = path.absolute()
        roots = [Path(self.config["local_root"]).absolute()]
        nas_root = str(self.config.get("storage", {}).get("nas_root", ""))
        if nas_root:
            roots.append(Path(nas_root).absolute())
        for root in roots:
            try:
                relative = candidate.relative_to(root)
            except ValueError:
                continue
            if not relative.parts:
                continue
            current = root
            for part in relative.parts:
                current /= part
                if current.is_symlink():
                    raise RollbackError(f"Se rechaza limpiar una ruta con enlaces simbólicos: {current}")
            resolved_root = root.resolve(strict=False)
            resolved_candidate = candidate.resolve(strict=False)
            try:
                resolved_relative = resolved_candidate.relative_to(resolved_root)
            except ValueError:
                continue
            if resolved_relative.parts:
                return candidate
        raise RollbackError(f"Se rechaza limpiar una ruta fuera del almacenamiento gestionado: {candidate}")

    def _cleanup_new_storage(self, existence: dict[str, bool]) -> None:
        for raw_path, existed in sorted(existence.items(), key=lambda item: len(Path(item[0]).parts), reverse=True):
            if existed:
                continue
            path = self._trusted_storage_path(Path(raw_path))
            if path.is_symlink():
                raise RollbackError(f"Se rechaza eliminar un almacenamiento enlazado: {path}")
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()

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

        self._reload_services(self.config_store.update(mutate))
        self.hooks.run(app_id, "configure", version=version, app_dir=app_dir, storage_paths=paths, timeout=300)
        env_path = app_dir / ".env"
        if not env_path.is_file():
            raise DockerError(f"{app_id}: configure no generó .env")
        os.chmod(env_path, 0o600)
        self.docker.compose_unlocked(app_dir, ["config"], timeout=120)
        return app_dir, paths, uses_nas

    def _restore_control_plane(
        self,
        app_id: str,
        config_snapshot: dict[str, Any],
        lock_snapshot: dict[str, Any],
        installed_snapshot: dict[str, Any] | None,
        secret_snapshot: tuple[Path, bytes | None],
    ) -> None:
        self.config_store.save(config_snapshot)
        self._reload_services(config_snapshot)
        self.version_lock.save(lock_snapshot)
        self.state.restore_application(app_id, installed_snapshot)
        self._restore_secret(*secret_snapshot)

    def _new_apply_transaction(self, operation_id: str, plan: ApplicationPlan) -> _ApplyTransaction:
        app_id = plan.app_id
        app_dir = Path(self.config["local_root"]) / app_id
        return _ApplyTransaction(
            operation_id=operation_id,
            plan=plan,
            installed=deepcopy(self.state.application(app_id)),
            config_snapshot=deepcopy(self.config),
            lock_snapshot=deepcopy(self.version_lock.data),
            secret_snapshot=self._secret_snapshot(app_id),
            app_dir=app_dir,
            app_dir_existed=app_dir.is_dir(),
            project_snapshot=self._snapshot_project(app_dir),
        )

    def _precheck_apply(self, transaction: _ApplyTransaction) -> None:
        app_id = transaction.plan.app_id
        self.state.step(transaction.operation_id, app_id, "precheck", "running")
        self._check_ports(app_id)
        candidate_paths, _ = self.storage.resolve_paths(app_id, self.catalog)
        transaction.storage_existence = {
            path: Path(path).exists() for path in candidate_paths.values()
        }
        self.state.step(transaction.operation_id, app_id, "precheck", "succeeded")

    def _create_safety_backup(self, transaction: _ApplyTransaction) -> None:
        plan = transaction.plan
        module = self.catalog.get(plan.app_id)
        if not (
            transaction.installed
            and plan.action in {"upgrade", "downgrade", "reconfigure"}
            and module.backup.get("supported")
        ):
            return
        self.state.step(transaction.operation_id, plan.app_id, "safety-backup", "running")
        transaction.safety_backup = self.backup.create(
            plan.app_id, reason=f"pre-{plan.action}", retention=False
        )
        self.state.step(
            transaction.operation_id,
            plan.app_id,
            "safety-backup",
            "succeeded",
            str(transaction.safety_backup["backup_id"]),
        )

    def _configure_apply(self, transaction: _ApplyTransaction) -> None:
        plan = transaction.plan
        self.state.step(transaction.operation_id, plan.app_id, "configure", "running")
        app_dir, paths, uses_nas = self._configure(plan.app_id, plan.target_version)
        transaction.app_dir = app_dir
        transaction.storage_paths = paths
        transaction.uses_nas = uses_nas
        self.state.step(transaction.operation_id, plan.app_id, "configure", "succeeded")

    def _run_apply_hook(self, transaction: _ApplyTransaction, hook: str) -> None:
        self.hooks.run(
            transaction.plan.app_id,
            hook,
            version=transaction.plan.target_version,
            app_dir=transaction.app_dir,
            storage_paths=transaction.storage_paths,
        )

    def _run_pre_apply_hooks(self, transaction: _ApplyTransaction) -> None:
        self._run_apply_hook(transaction, "pre_apply")
        if transaction.plan.action == "install":
            self._run_apply_hook(transaction, "pre_install")
        elif transaction.plan.action in {"upgrade", "downgrade"}:
            self._run_apply_hook(transaction, "pre_upgrade")

    def _deploy_apply(self, transaction: _ApplyTransaction) -> None:
        plan = transaction.plan
        self.state.step(transaction.operation_id, plan.app_id, "pull", "running")
        self.pull(plan.app_id, plan.target_version)
        transaction.image_lock = self.docker.write_image_lock(transaction.app_dir)
        self.state.step(transaction.operation_id, plan.app_id, "pull", "succeeded")
        self.state.step(transaction.operation_id, plan.app_id, "deploy", "running")
        transaction.deployment_started = True
        self.docker.compose(
            transaction.app_dir, ["up", "-d", "--remove-orphans"], timeout=3600
        )
        self.state.step(transaction.operation_id, plan.app_id, "deploy", "succeeded")

    def _healthcheck_apply(self, transaction: _ApplyTransaction) -> None:
        plan = transaction.plan
        self.state.step(transaction.operation_id, plan.app_id, "healthcheck", "running")
        self.health.wait(
            plan.app_id, transaction.app_dir, plan.target_version, transaction.storage_paths
        )
        self.state.step(transaction.operation_id, plan.app_id, "healthcheck", "succeeded")

    def _run_post_apply_hooks(self, transaction: _ApplyTransaction) -> None:
        if transaction.plan.action == "install":
            self._run_apply_hook(transaction, "post_install")
        elif transaction.plan.action in {"upgrade", "downgrade"}:
            self._run_apply_hook(transaction, "post_upgrade")
        self._run_apply_hook(transaction, "post_apply")

    def _commit_apply(self, transaction: _ApplyTransaction) -> None:
        plan = transaction.plan
        module = self.catalog.get(plan.app_id)
        self.state.step(transaction.operation_id, plan.app_id, "commit", "running")
        configured_checksum = deployment_checksum(
            module.checksum, self.config.get("apps", {}).get(plan.app_id, {})
        )
        self.version_lock.update_app(
            plan.app_id, plan.target_version, configured_checksum, transaction.image_lock
        )
        self.state.upsert_application(
            plan.app_id,
            version=plan.target_version,
            enabled=True,
            uses_nas=transaction.uses_nas,
            module_schema=int(module.raw["schema_version"]),
            module_checksum=configured_checksum,
            storage_paths=transaction.storage_paths,
            image_lock=transaction.image_lock,
        )
        self.state.step(transaction.operation_id, plan.app_id, "commit", "succeeded")

    def _execute_apply_transaction(self, transaction: _ApplyTransaction) -> None:
        self._precheck_apply(transaction)
        self._create_safety_backup(transaction)
        self._configure_apply(transaction)
        self._run_pre_apply_hooks(transaction)
        self._deploy_apply(transaction)
        self._healthcheck_apply(transaction)
        self._run_post_apply_hooks(transaction)
        self._commit_apply(transaction)

    def _record_rollback_step(
        self, transaction: _ApplyTransaction, status: str, detail: str = ""
    ) -> None:
        try:
            self.state.step(
                transaction.operation_id, transaction.plan.app_id, "rollback", status, detail
            )
        except Exception as secondary:
            if self.logger is not None:
                self.logger.warning(
                    "No se pudo registrar el estado secundario del rollback de %s: %s",
                    transaction.plan.app_id,
                    secondary,
                )

    def _restore_safety_backup(self, transaction: _ApplyTransaction) -> None:
        if not transaction.safety_backup or not transaction.installed:
            return
        app_id = transaction.plan.app_id
        materialized_root = Path(
            tempfile.mkdtemp(prefix=f"rollback-{app_id}-", dir=self.context.paths.state_dir)
        )
        try:
            payload, snapshot_root = self.backup.materialize(
                str(transaction.safety_backup["path"]), materialized_root
            )
            self.hooks.run(
                app_id,
                "restore",
                version=transaction.installed["version"],
                app_dir=transaction.app_dir,
                storage_paths=transaction.installed["storage_paths"],
                timeout=86400,
                restore_source=payload,
                restore_snapshot_root=snapshot_root,
            )
        finally:
            shutil.rmtree(materialized_root, ignore_errors=True)

    def _restart_previous_deployment(self, transaction: _ApplyTransaction) -> None:
        if not transaction.installed:
            self._cleanup_new_storage(transaction.storage_existence)
            self._restore_project(
                transaction.project_snapshot, transaction.app_dir, transaction.app_dir_existed
            )
            return
        self.docker.compose(
            transaction.app_dir,
            ["up", "-d", "--remove-orphans"],
            check=False,
            timeout=1800,
        )
        self.health.wait(
            transaction.plan.app_id,
            transaction.app_dir,
            transaction.installed["version"],
            transaction.installed["storage_paths"],
        )

    def _rollback_apply(
        self, transaction: _ApplyTransaction, primary_error: BaseException
    ) -> None:
        self._record_rollback_step(transaction, "running", str(primary_error))
        try:
            if transaction.deployment_started:
                self.docker.compose(transaction.app_dir, ["down"], check=False, timeout=600)
            self._restore_project(
                transaction.project_snapshot, transaction.app_dir, transaction.app_dir_existed
            )
            self._restore_control_plane(
                transaction.plan.app_id,
                transaction.config_snapshot,
                transaction.lock_snapshot,
                transaction.installed,
                transaction.secret_snapshot,
            )
            self._restore_safety_backup(transaction)
            self._restart_previous_deployment(transaction)
            self._record_rollback_step(transaction, "succeeded")
        except BaseException as rollback_error:
            self._record_rollback_step(transaction, "failed", str(rollback_error))
            raise RollbackError(
                f"Falló {transaction.plan.app_id} y también su rollback: {rollback_error}",
                primary_error=primary_error,
                rollback_error=rollback_error,
            ) from rollback_error

    def apply_one(self, operation_id: str, plan: ApplicationPlan) -> None:
        lock_path = self.context.paths.locks_dir / "apps" / f"{plan.app_id}.lock"
        with file_lock(lock_path, timeout=30):
            transaction = self._new_apply_transaction(operation_id, plan)
            try:
                self._execute_apply_transaction(transaction)
            except BaseException as primary_error:
                self._rollback_apply(transaction, primary_error)
                raise
            finally:
                shutil.rmtree(transaction.project_snapshot, ignore_errors=True)

