from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ..db import StateStore
from ..errors import BackupError, MissingDependencyError
from ..runner import CommandRunner
from ..storage import StorageManager
from ..types import JsonObject


@dataclass(frozen=True, slots=True)
class ResticSnapshot:
    snapshot_id: str
    time: str
    paths: tuple[str, ...]
    tags: tuple[str, ...]

    @classmethod
    def from_json(cls, value: object) -> ResticSnapshot:
        if not isinstance(value, dict):
            raise BackupError("Restic devolvió un snapshot inválido")
        snapshot_id = str(value.get("short_id") or value.get("id") or "")
        if not snapshot_id:
            raise BackupError("Restic devolvió un snapshot sin identificador")
        raw_paths = value.get("paths", [])
        raw_tags = value.get("tags", [])
        if not isinstance(raw_paths, list) or not isinstance(raw_tags, list):
            raise BackupError("Restic devolvió paths o tags inválidos")
        return cls(
            snapshot_id=snapshot_id,
            time=str(value.get("time", "")),
            paths=tuple(str(item) for item in raw_paths),
            tags=tuple(str(item) for item in raw_tags),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "id": self.snapshot_id,
            "time": self.time,
            "paths": list(self.paths),
            "tags": list(self.tags),
        }


class ResticBackend:
    def __init__(
        self,
        config: JsonObject,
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
        backup = self.config.get("backup", {})
        return str(backup.get("restic_repository", "")) if isinstance(backup, dict) else ""

    @property
    def password_file(self) -> str:
        backup = self.config.get("backup", {})
        return str(backup.get("restic_password_file", "")) if isinstance(backup, dict) else ""

    def environment(self) -> dict[str, str]:
        if not self.repository or not self.password_file:
            raise BackupError("Restic necesita repository y password_file")
        password = Path(self.password_file)
        if password.is_symlink() or not password.is_file():
            raise BackupError(f"Fichero de contraseña Restic no disponible: {password}")
        return {
            "PATH": os.environ.get(
                "PATH",
                "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            ),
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
        storage = self.config.get("storage", {})
        nas_root_raw = str(storage.get("nas_root", "")) if isinstance(storage, dict) else ""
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

    @staticmethod
    def _require_binary() -> None:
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
        if not isinstance(data, dict):
            raise BackupError("Restic devolvió una configuración inválida")
        repository_id = str(data.get("id", ""))
        if not repository_id:
            raise BackupError("No se pudo obtener el identificador del repositorio Restic")
        return repository_id

    def ensure_exists(self) -> str:
        repository_id = self.repository_id()
        known = self.state.restic_repository_record(self.repository)
        if known and known.repository_id != repository_id:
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
            if isinstance(data, dict) and data.get("message_type") == "summary":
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
            [
                "restic",
                "forget",
                "--tag",
                f"homelab:{app_id}",
                "--keep-last",
                str(keep_last),
                "--prune",
            ],
            env=self.environment(),
            inherit_environment=False,
            timeout=86400,
        )

    def snapshot_models(self, app_id: str) -> tuple[ResticSnapshot, ...]:
        self.ensure_exists()
        result = self.runner.run(
            ["restic", "snapshots", "--tag", f"homelab:{app_id}", "--json"],
            env=self.environment(),
            inherit_environment=False,
            timeout=120,
        )
        try:
            data = json.loads(result.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise BackupError("Restic devolvió una lista de snapshots inválida") from exc
        if not isinstance(data, list):
            raise BackupError("Restic devolvió una lista de snapshots inválida")
        return tuple(ResticSnapshot.from_json(item) for item in data)

    def snapshots(self, app_id: str) -> list[JsonObject]:
        """Adaptador compatible para presentadores antiguos."""
        return [snapshot.to_mapping() for snapshot in self.snapshot_models(app_id)]
