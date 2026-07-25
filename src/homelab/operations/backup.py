from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..catalog import Catalog
from ..config import atomic_write_json
from ..context import AppContext
from ..db import StateStore
from ..errors import BackupError, MissingDependencyError
from ..locks import file_lock
from ..models import ApplicationModule
from ..types import JsonObject
from ..paths import managed_child
from ..runner import CommandRunner
from ..services import DockerService
from ..storage import StorageManager
from .hooks import HookExecutor

_CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_BACKUP_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-[0-9a-f]{8}$")


@dataclass(slots=True)
class _BackupTransaction:
    app_id: str
    module: ApplicationModule
    installed: JsonObject
    storage_paths: dict[str, str]
    backend: str
    backup_id: str
    root: Path
    temp: Path
    payload: Path
    external_file: Path
    external: list[tuple[str, Path]] = field(default_factory=list)
    manifest: JsonObject = field(default_factory=dict)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_relative(root: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or not candidate.parts or ".." in candidate.parts:
        raise BackupError(f"Ruta de checksum insegura: {relative}")
    resolved_root = root.resolve(strict=True)
    path = root / candidate
    try:
        path.resolve(strict=False).relative_to(resolved_root)
    except ValueError as exc:
        raise BackupError(f"Ruta de checksum fuera del backup: {relative}") from exc
    return path


def _regular_files(root: Path) -> dict[str, Path]:
    if root.is_symlink() or not root.is_dir():
        raise BackupError(f"El backup no es un directorio regular: {root}")
    result: dict[str, Path] = {}
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in list(directories):
            path = current_path / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise BackupError(f"El backup contiene un enlace simbólico: {path.relative_to(root)}")
            if not stat.S_ISDIR(mode):
                raise BackupError(f"El backup contiene una entrada especial: {path.relative_to(root)}")
        for name in files:
            path = current_path / name
            relative = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise BackupError(f"El backup contiene un enlace simbólico: {relative}")
            if not stat.S_ISREG(mode):
                raise BackupError(f"El backup contiene una entrada especial: {relative}")
            if relative != "SHA256SUMS":
                result[relative] = path
    return result


def write_checksums(root: Path) -> None:
    files = _regular_files(root)
    entries = [f"{_sha256(path)}  {relative}" for relative, path in sorted(files.items())]
    checksum_file = root / "SHA256SUMS"
    checksum_file.write_text("\n".join(entries) + "\n", encoding="utf-8")
    os.chmod(checksum_file, 0o600)


def verify_checksums(root: Path) -> None:
    checksum_file = root / "SHA256SUMS"
    if checksum_file.is_symlink() or not checksum_file.is_file():
        raise BackupError(f"Falta {checksum_file}")
    expected_paths: dict[str, str] = {}
    for line in checksum_file.read_text(encoding="utf-8").splitlines():
        expected, separator, relative = line.partition("  ")
        if not separator or not _CHECKSUM_RE.fullmatch(expected):
            raise BackupError(f"Línea de checksum inválida: {line}")
        if relative in expected_paths:
            raise BackupError(f"Checksum duplicado: {relative}")
        path = _safe_relative(root, relative)
        if path.is_symlink() or not path.is_file() or not stat.S_ISREG(path.lstat().st_mode):
            raise BackupError(f"Fichero de backup inválido: {relative}")
        expected_paths[relative] = expected
    actual = _regular_files(root)
    if set(actual) != set(expected_paths):
        missing = sorted(set(expected_paths) - set(actual))
        extra = sorted(set(actual) - set(expected_paths))
        raise BackupError(f"Contenido distinto del manifiesto de checksums; faltan={missing}, sobran={extra}")
    for relative, path in actual.items():
        if _sha256(path) != expected_paths[relative]:
            raise BackupError(f"Checksum incorrecto: {relative}")


class ResticBackend:
    def __init__(
        self,
        config: dict[str, Any],
        runner: CommandRunner,
        state: StateStore,
        storage: StorageManager,
    ) -> None:
        self.config = config
        self.runner = runner
        self.state = state
        self.storage = storage

    @property
    def repository(self) -> str:
        return str(self.config["backup"].get("restic_repository", ""))

    @property
    def password_file(self) -> str:
        return str(self.config["backup"].get("restic_password_file", ""))

    def environment(self) -> dict[str, str]:
        if not self.repository or not self.password_file:
            raise BackupError("Restic necesita repository y password_file")
        password = Path(self.password_file)
        if password.is_symlink() or not password.is_file():
            raise BackupError(f"Fichero de contraseña Restic no disponible: {password}")
        return {
            "PATH": os.environ.get("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
            "HOME": str(Path.home()),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "RESTIC_REPOSITORY": self.repository,
            "RESTIC_PASSWORD_FILE": self.password_file,
        }

    def _local_path(self) -> Path | None:
        repository = self.repository
        if repository.startswith("local:"):
            return Path(repository.split(":", 1)[1]).expanduser()
        parsed = urlparse(repository)
        if parsed.scheme:
            return None
        return Path(repository).expanduser()

    def _validate_destination(self, *, create: bool) -> tuple[str, str]:
        local = self._local_path()
        if local is None:
            return "", "remote"
        nas_root_raw = str(self.config["storage"].get("nas_root", ""))
        mountpoint = ""
        filesystem = "local"
        if nas_root_raw:
            nas_root = Path(nas_root_raw).expanduser()
            try:
                local.resolve(strict=False).relative_to(nas_root.resolve(strict=False))
            except ValueError:
                pass
            else:
                status = self.storage.require_nas_path(local, require_write=create)
                mountpoint = str(status.mountpoint or "")
                filesystem = status.filesystem
        if local.is_symlink():
            raise BackupError(f"Se rechaza un enlace simbólico como repositorio Restic: {local}")
        if create:
            local.parent.mkdir(parents=True, exist_ok=True)
        return mountpoint, filesystem

    def _require_binary(self) -> None:
        if shutil.which("restic") is None:
            raise MissingDependencyError("Restic no está instalado")

    def repository_id(self) -> str:
        self._require_binary()
        self._validate_destination(create=False)
        result = self.runner.run(
            ["restic", "cat", "config"],
            env=self.environment(),
            inherit_environment=False,
            check=False,
            timeout=120,
        )
        if result.returncode != 0:
            raise BackupError("El repositorio Restic no existe o no es accesible")
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise BackupError("Restic devolvió una configuración inválida") from exc
        repository_id = str(data.get("id", ""))
        if not repository_id:
            raise BackupError("No se pudo obtener el identificador del repositorio Restic")
        return repository_id

    def ensure_exists(self) -> str:
        repository_id = self.repository_id()
        known = self.state.backup_repository(self.repository)
        if known and str(known.get("repository_id")) != repository_id:
            raise BackupError(
                "El repositorio Restic no coincide con el registrado. "
                "Revisa el montaje antes de continuar."
            )
        mountpoint, filesystem = self._validate_destination(create=False)
        self.state.record_backup_repository(
            self.repository,
            backend="restic",
            repository_id=repository_id,
            mountpoint=mountpoint,
            filesystem=filesystem,
        )
        return repository_id

    def initialize(self) -> str:
        self._require_binary()
        mountpoint, filesystem = self._validate_destination(create=True)
        result = self.runner.run(
            ["restic", "cat", "config"],
            env=self.environment(),
            inherit_environment=False,
            check=False,
            timeout=120,
        )
        if result.returncode != 0:
            self.runner.run(
                ["restic", "init"],
                env=self.environment(),
                inherit_environment=False,
                timeout=120,
            )
        repository_id = self.repository_id()
        self.state.record_backup_repository(
            self.repository,
            backend="restic",
            repository_id=repository_id,
            mountpoint=mountpoint,
            filesystem=filesystem,
        )
        return repository_id

    def backup(self, app_id: str, payload: Path, external_paths: list[Path]) -> str:
        self.ensure_exists()
        command = [
            "restic",
            "backup",
            str(payload),
            *[str(path) for path in external_paths],
            "--tag",
            f"homelab:{app_id}",
            "--json",
        ]
        result = self.runner.run(
            command,
            env=self.environment(),
            inherit_environment=False,
            timeout=86400,
        )
        snapshot = ""
        for line in result.stdout.splitlines():
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if data.get("message_type") == "summary":
                snapshot = str(data.get("snapshot_id", ""))
        if not snapshot:
            raise BackupError("Restic no devolvió el ID del snapshot")
        return snapshot

    def verify_snapshot(self, snapshot: str) -> None:
        self.ensure_exists()
        result = self.runner.run(
            ["restic", "snapshots", snapshot, "--json"],
            env=self.environment(),
            inherit_environment=False,
            check=False,
            timeout=120,
        )
        if result.returncode != 0:
            raise BackupError(f"No se pudo verificar el snapshot Restic {snapshot}")
        try:
            data = json.loads(result.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise BackupError("Respuesta inválida al verificar el snapshot Restic") from exc
        if not isinstance(data, list) or not data:
            raise BackupError(f"El snapshot Restic {snapshot} no existe")

    def restore(self, snapshot: str, target: Path) -> Path:
        self.ensure_exists()
        target.mkdir(parents=True, exist_ok=True)
        self.runner.run(
            ["restic", "restore", snapshot, "--target", str(target)],
            env=self.environment(),
            inherit_environment=False,
            timeout=86400,
        )
        return target

    def forget(self, app_id: str, keep_last: int) -> None:
        self.ensure_exists()
        self.runner.run(
            ["restic", "forget", "--tag", f"homelab:{app_id}", "--keep-last", str(keep_last), "--prune"],
            env=self.environment(),
            inherit_environment=False,
            timeout=86400,
        )

    def snapshots(self, app_id: str) -> list[dict[str, Any]]:
        self.ensure_exists()
        result = self.runner.run(
            ["restic", "snapshots", "--tag", f"homelab:{app_id}", "--json"],
            env=self.environment(),
            inherit_environment=False,
            timeout=120,
        )
        data = json.loads(result.stdout or "[]")
        return data if isinstance(data, list) else []


class BackupManager:
    def __init__(
        self,
        context: AppContext,
        config: dict[str, Any],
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
        if not module.backup.get("supported"):
            raise BackupError(f"{app_id} no declara soporte de backup")
        installed = self.state.application(app_id)
        if not installed:
            raise BackupError(f"{app_id} no está instalado")
        raw_storage_paths = installed.get("storage_paths", {})
        storage_paths = (
            {str(key): str(value) for key, value in raw_storage_paths.items()}
            if isinstance(raw_storage_paths, dict)
            else {}
        )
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
            version=str(transaction.installed["version"]),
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
            "application_version": str(transaction.installed["version"]),
            "installer_version": (self.context.source_root / "VERSION")
            .read_text(encoding="utf-8")
            .strip(),
            "module_checksum": transaction.module.checksum,
            "created_at": datetime.now().astimezone().isoformat(),
            "server": str(self.config["network"].get("server_ip", "")),
            "reason": reason,
            "consistency": str(transaction.module.backup.get("consistency", "unknown")),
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
            str(transaction.installed["version"]),
            str(transaction.module.backup.get("consistency", "unknown")),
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
        self, transaction: _BackupTransaction, error: Exception
    ) -> None:
        shutil.rmtree(transaction.temp, ignore_errors=True)
        self.state.record_backup(
            transaction.backup_id,
            transaction.app_id,
            transaction.backend,
            str(transaction.temp),
            str(transaction.installed["version"]),
            str(transaction.module.backup.get("consistency", "unknown")),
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
            except Exception as error:
                self._record_backup_failure(transaction, error)
                raise

    @staticmethod
    def _filesystem_retention(root: Path, keep: int) -> None:
        """Elimina únicamente backups gestionados y nunca entradas ambiguas o simbólicas."""
        if keep < 1:
            raise BackupError("La retención debe conservar al menos un backup")
        backups: list[tuple[datetime, Path]] = []
        for item in root.iterdir():
            if item.is_symlink() or not _BACKUP_ID_RE.fullmatch(item.name):
                continue
            try:
                mode = item.lstat().st_mode
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(mode):
                continue
            manifest = item / "manifest.json"
            checksums = item / "SHA256SUMS"
            if manifest.is_symlink() or checksums.is_symlink():
                continue
            if not manifest.is_file() or not checksums.is_file():
                continue
            try:
                metadata = json.loads(manifest.read_text(encoding="utf-8"))
                created_at = datetime.fromisoformat(str(metadata["created_at"]))
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=timezone.utc)
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                continue
            if metadata.get("backup_id") != item.name:
                continue
            backups.append((created_at, item))
        ordered = [item for _created_at, item in sorted(backups, key=lambda entry: (entry[0], entry[1].name), reverse=True)]
        for old in ordered[keep:]:
            # Vuelve a comprobar que sigue siendo un hijo directo antes de borrar.
            managed_child(old, root)
            if old.parent.resolve(strict=True) != root.resolve(strict=True) or old.is_symlink():
                raise BackupError(f"Backup inseguro durante la retención: {old}")
            shutil.rmtree(old)

    def verify(self, source: Path) -> dict[str, Any]:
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
        return data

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
