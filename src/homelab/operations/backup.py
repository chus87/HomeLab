from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

from ..catalog import Catalog
from ..config import atomic_write_json
from ..context import AppContext
from ..db import StateStore
from ..errors import BackupError
from ..locks import file_lock
from ..models import ApplicationModule, InstalledApplication
from ..types import JsonObject
from ..runner import CommandRunner
from ..services import DockerService
from ..storage import StorageManager
from .backup_integrity import verify_checksums, write_checksums
from .backup_retention import prune_filesystem_backups
from .hooks import HookExecutor
from .restic_backend import ResticBackend

_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

@dataclass(slots=True)
class _BackupTransaction:
    app_id: str
    module: ApplicationModule
    installed: InstalledApplication
    storage_paths: dict[str, str]
    backend: str
    backup_id: str
    root: Path
    temp: Path
    payload: Path
    external_file: Path
    external: list[tuple[str, Path]] = field(default_factory=list)
    manifest: JsonObject = field(default_factory=dict)


class BackupManager:
    def __init__(
        self,
        context: AppContext,
        config: JsonObject,
        catalog: Catalog,
        state: StateStore,
        hooks: HookExecutor,
        docker: DockerService,
        runner: CommandRunner,
        storage: StorageManager,
        logger=None,
    ) -> None:
        self.context = context
        self.config = config
        self.catalog = catalog
        self.state = state
        self.hooks = hooks
        self.docker = docker
        self.runner = runner
        self.storage = storage
        self.logger = logger
        self.restic = ResticBackend(config, runner, state, storage)

    def backup_root(self) -> Path:
        root = str(self.config["storage"].get("backup_root", ""))
        if not root:
            root = str(Path(self.config["local_root"]) / "backups")
        return Path(root).expanduser()

    def initialize_backend(self) -> dict[str, str]:
        backend = str(self.config["backup"]["backend"])
        if backend != "restic":
            raise BackupError("La inicialización explícita solo se aplica al backend Restic")
        repository_id = self.restic.initialize()
        return {"backend": "restic", "repository": self.restic.repository, "repository_id": repository_id}

    @staticmethod
    def _allowed_external(path: Path, storage_paths: dict[str, str]) -> bool:
        resolved = path.resolve(strict=True)
        for configured in storage_paths.values():
            root = Path(configured).resolve(strict=False)
            try:
                resolved.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    def _external_paths(self, external_file: Path, storage_paths: dict[str, str]) -> list[tuple[str, Path]]:
        result: list[tuple[str, Path]] = []
        labels: set[str] = set()
        for line in external_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            label, separator, source = line.partition("\t")
            if not separator or not _LABEL_RE.fullmatch(label) or label in labels:
                raise BackupError(f"Registro externo inválido: {line}")
            path = Path(source)
            if not path.is_absolute() or path.is_symlink() or not path.is_dir():
                raise BackupError(f"Ruta externa no disponible o insegura: {path}")
            if not self._allowed_external(path, storage_paths):
                raise BackupError(f"El hook intentó copiar una ruta no declarada: {path}")
            nas_root_raw = str(self.config["storage"].get("nas_root", ""))
            if nas_root_raw:
                try:
                    path.resolve(strict=True).relative_to(Path(nas_root_raw).resolve(strict=False))
                except ValueError:
                    pass
                else:
                    self.storage.require_nas_path(path)
            labels.add(label)
            result.append((label, path))
        return result

    def _new_backup_transaction(self, app_id: str) -> _BackupTransaction:
        module = self.catalog.get(app_id)
        if not module.backup.supported:
            raise BackupError(f"{app_id} no declara soporte de backup")
        installed = self.state.installed_application(app_id)
        if not installed:
            raise BackupError(f"{app_id} no está instalado")
        storage_paths = dict(installed.storage_paths)
        backend = str(self.config["backup"]["backend"])
        backup_id = f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}-{uuid.uuid4().hex[:8]}"
        root_base = self.backup_root()
        self.storage.validate_backup_root(root_base, require_write=True)
        root = root_base / app_id
        if not self.context.dry_run:
            root.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix=f".{backup_id}.partial-", dir=root))
        payload = temp / "payload"
        payload.mkdir()
        external_file = temp / "external-paths.tsv"
        external_file.touch(mode=0o600)
        return _BackupTransaction(
            app_id=app_id,
            module=module,
            installed=installed,
            storage_paths=storage_paths,
            backend=backend,
            backup_id=backup_id,
            root=root,
            temp=temp,
            payload=payload,
            external_file=external_file,
        )

    def _copy_backup_project(self, transaction: _BackupTransaction) -> None:
        project = transaction.payload / "project"
        project.mkdir()
        app_dir = Path(self.config["local_root"]) / transaction.app_id
        for name in (
            "compose.yaml",
            "compose.lock.yaml",
            ".env",
            "module.json",
            "versions.json",
            "nginx-advanced.conf",
        ):
            source = app_dir / name
            if source.is_file() and not source.is_symlink():
                shutil.copy2(source, project / name)
        shutil.copy2(transaction.module.module_dir / "app.json", project / "app.json")
        shutil.copy2(
            transaction.module.module_dir / "versions.json", project / "catalog-versions.json"
        )

    def _run_backup_hook(self, transaction: _BackupTransaction) -> None:
        app_dir = Path(self.config["local_root"]) / transaction.app_id
        self.hooks.run(
            transaction.app_id,
            "backup",
            version=transaction.installed.version,
            app_dir=app_dir,
            storage_paths=transaction.storage_paths,
            timeout=86400,
            backup_tmp=transaction.payload,
            backup_external_file=transaction.external_file,
        )
        transaction.external = self._external_paths(
            transaction.external_file, transaction.storage_paths
        )

    def _build_backup_manifest(
        self, transaction: _BackupTransaction, reason: str
    ) -> JsonObject:
        return {
            "schema_version": 3,
            "backup_id": transaction.backup_id,
            "application": transaction.app_id,
            "application_version": transaction.installed.version,
            "installer_version": (self.context.source_root / "VERSION")
            .read_text(encoding="utf-8")
            .strip(),
            "module_checksum": transaction.module.checksum,
            "created_at": datetime.now().astimezone().isoformat(),
            "server": str(self.config["network"].get("server_ip", "")),
            "reason": reason,
            "consistency": transaction.module.backup.consistency,
            "backend": transaction.backend,
            "external_paths": {
                label: str(path) for label, path in transaction.external
            },
        }

    @staticmethod
    def _write_and_verify_manifest(transaction: _BackupTransaction) -> None:
        atomic_write_json(transaction.payload / "manifest.json", transaction.manifest, mode=0o600)
        write_checksums(transaction.payload)
        verify_checksums(transaction.payload)

    def _copy_external_payloads(self, transaction: _BackupTransaction) -> None:
        if not transaction.external:
            return
        external_root = transaction.payload / "external"
        for label, source in transaction.external:
            destination = external_root / label
            destination.parent.mkdir(parents=True, exist_ok=True)
            self.runner.run(
                ["rsync", "-aH", "--delete", "--safe-links", f"{source}/", f"{destination}/"],
                timeout=86400,
            )
        transaction.manifest["external_paths"] = {
            label: f"external/{label}" for label, _source in transaction.external
        }
        self._write_and_verify_manifest(transaction)

    def _persist_filesystem_backup(
        self, transaction: _BackupTransaction, *, retention: bool
    ) -> str:
        final = transaction.root / transaction.backup_id
        self._copy_external_payloads(transaction)
        os.replace(transaction.payload, final)
        shutil.rmtree(transaction.temp, ignore_errors=True)
        if bool(self.config["backup"].get("verify_after_backup", True)):
            verify_checksums(final)
        if retention:
            self._filesystem_retention(
                transaction.root, int(self.config["schedules"]["retention"])
            )
        return str(final)

    def _persist_restic_backup(
        self, transaction: _BackupTransaction, *, retention: bool
    ) -> str:
        snapshot = self.restic.backup(
            transaction.app_id,
            transaction.payload,
            [path for _label, path in transaction.external],
        )
        transaction.manifest["snapshot_id"] = snapshot
        descriptor = transaction.root / f"{transaction.backup_id}.restic.json"
        atomic_write_json(descriptor, transaction.manifest, mode=0o600)
        if bool(self.config["backup"].get("verify_after_backup", True)):
            self.restic.verify_snapshot(snapshot)
        shutil.rmtree(transaction.temp, ignore_errors=True)
        if retention:
            self.restic.forget(
                transaction.app_id, int(self.config["schedules"]["retention"])
            )
        return f"restic:{snapshot}"

    def _persist_backup(
        self, transaction: _BackupTransaction, *, retention: bool
    ) -> str:
        if transaction.backend == "filesystem":
            return self._persist_filesystem_backup(transaction, retention=retention)
        if transaction.backend == "restic":
            return self._persist_restic_backup(transaction, retention=retention)
        raise BackupError(f"Backend de backup desconocido: {transaction.backend}")

    def _record_backup_success(
        self, transaction: _BackupTransaction, location: str
    ) -> JsonObject:
        self.state.record_backup(
            transaction.backup_id,
            transaction.app_id,
            transaction.backend,
            location,
            transaction.installed.version,
            transaction.module.backup.consistency,
            "succeeded",
            transaction.manifest,
            verified=True,
        )
        return {
            "backup_id": transaction.backup_id,
            "path": location,
            "manifest": transaction.manifest,
        }

    def _record_backup_failure(
        self, transaction: _BackupTransaction, error: BaseException
    ) -> None:
        shutil.rmtree(transaction.temp, ignore_errors=True)
        self.state.record_backup(
            transaction.backup_id,
            transaction.app_id,
            transaction.backend,
            str(transaction.temp),
            transaction.installed.version,
            transaction.module.backup.consistency,
            "failed",
            {"error": str(error)},
            verified=False,
        )

    def create(
        self, app_id: str, *, reason: str = "manual", retention: bool = True
    ) -> JsonObject:
        lock_path = self.context.paths.locks_dir / f"backup-{app_id}.lock"
        with file_lock(lock_path, timeout=30):
            transaction = self._new_backup_transaction(app_id)
            try:
                self._copy_backup_project(transaction)
                self._run_backup_hook(transaction)
                transaction.manifest = self._build_backup_manifest(transaction, reason)
                self._write_and_verify_manifest(transaction)
                location = self._persist_backup(transaction, retention=retention)
                return self._record_backup_success(transaction, location)
            except BaseException as error:
                self._record_backup_failure(transaction, error)
                raise

    _filesystem_retention = staticmethod(prune_filesystem_backups)

    def verify(self, source: Path) -> JsonObject:
        source = source.expanduser()
        if source.is_symlink() or not source.is_dir():
            raise BackupError(f"Origen de backup inválido: {source}")
        verify_checksums(source)
        manifest_path = source / "manifest.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise BackupError("Falta manifest.json")
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BackupError("Manifiesto de backup inválido") from exc
        if not isinstance(data, dict) or not data.get("application"):
            raise BackupError("Manifiesto de backup inválido")
        if int(data.get("schema_version", 0)) not in {2, 3}:
            raise BackupError("Versión de manifiesto de backup no compatible")
        return cast(JsonObject, data)

    def materialize(self, source: str, target: Path) -> tuple[Path, Path | None]:
        if source.startswith("restic:"):
            snapshot = source.split(":", 1)[1]
            if not snapshot or not re.fullmatch(r"[0-9a-fA-F]{8,64}", snapshot):
                raise BackupError("ID de snapshot Restic inválido")
            restored = self.restic.restore(snapshot, target)
            candidates = [path for path in restored.rglob("manifest.json") if path.is_file() and not path.is_symlink()]
            if not candidates:
                raise BackupError("El snapshot Restic no contiene manifest.json")
            if len(candidates) != 1:
                raise BackupError(
                    f"El snapshot Restic contiene {len(candidates)} manifiestos y la restauración es ambigua"
                )
            payload = candidates[0].parent
            self.verify(payload)
            return payload, restored
        path = Path(source).expanduser()
        self.verify(path)
        return path, None
