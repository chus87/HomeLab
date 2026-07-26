from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .catalog import Catalog
from .context import AppContext
from .errors import ConfigurationError, NasUnavailableError
from .paths import managed_child
from .runner import CommandRunner
from .types import JsonObject

NETWORK_TYPES = {"nfs", "nfs4", "cifs", "smb3"}
MIN_BACKUP_FREE_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class NasStatus:
    available: bool
    mountpoint: Path | None
    filesystem: str
    detail: str


class StorageManager:
    @staticmethod
    def _is_within(path: Path, root: Path) -> bool:
        try:
            path.resolve(strict=False).relative_to(root.resolve(strict=False))
        except ValueError:
            return False
        return True

    def __init__(self, context: AppContext, config: JsonObject, runner: CommandRunner, logger=None) -> None:
        self.context = context
        self.config = config
        self.runner = runner
        self.logger = logger

    def network_mounts(self) -> list[tuple[Path, str]]:
        result = self.runner.run(["findmnt", "-rn", "-t", "nfs,nfs4,cifs,smb3", "-o", "TARGET,FSTYPE"], check=False)
        mounts: list[tuple[Path, str]] = []
        for line in result.stdout.splitlines():
            parts = line.rsplit(maxsplit=1)
            if len(parts) == 2:
                mounts.append((Path(parts[0]), parts[1]))
        return mounts

    def _find_mount(self, path: Path) -> tuple[Path | None, str]:
        result = self.runner.run(
            ["findmnt", "-rn", "-T", str(path), "-o", "TARGET,FSTYPE"],
            check=False,
        )
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if not lines:
            return None, ""
        parts = lines[-1].rsplit(maxsplit=1)
        return (Path(parts[0]), parts[1] if len(parts) == 2 else "")

    def nas_status(self) -> NasStatus:
        storage = self.config["storage"]
        mount_raw = str(storage.get("nas_mount", ""))
        if not mount_raw:
            mounts = self.network_mounts()
            if not mounts:
                return NasStatus(False, None, "", "No hay montajes NFS/SMB")
            mount, filesystem = mounts[0]
        else:
            configured_mount = Path(mount_raw).expanduser()
            mount, filesystem = self._find_mount(configured_mount)
            if mount is None:
                return NasStatus(False, configured_mount, "", "La ruta no es un montaje")
            if mount.resolve(strict=False) != configured_mount.resolve(strict=False):
                return NasStatus(
                    False,
                    configured_mount,
                    filesystem,
                    f"{configured_mount} no es el punto de montaje real ({mount})",
                )
            mount = configured_mount
        if filesystem not in NETWORK_TYPES:
            return NasStatus(False, mount, filesystem, f"Sistema de archivos no admitido: {filesystem}")
        nas_root = Path(storage.get("nas_root") or mount / "dockers").expanduser()
        try:
            managed_child(nas_root, mount)
        except ConfigurationError as exc:
            return NasStatus(False, mount, filesystem, str(exc))
        sentinel = nas_root / ".homelab-nas"
        if sentinel.is_symlink() or not sentinel.is_file():
            return NasStatus(False, mount, filesystem, f"Falta la sentinela regular {sentinel}")
        return NasStatus(True, mount, filesystem, "NAS disponible")

    def require_nas_path(
        self,
        path: Path,
        *,
        require_write: bool = False,
        min_free_bytes: int = 0,
    ) -> NasStatus:
        status = self.nas_status()
        if not status.available or status.mountpoint is None:
            raise NasUnavailableError(status.detail)
        nas_root_raw = str(self.config["storage"].get("nas_root", "")).strip()
        if not nas_root_raw:
            raise NasUnavailableError("No hay raíz NAS configurada")
        nas_root = Path(nas_root_raw).expanduser()
        resolved = managed_child(path, nas_root)
        mount, filesystem = self._find_mount(nas_root)
        if mount is None or mount.resolve(strict=False) != status.mountpoint.resolve(strict=False):
            raise NasUnavailableError("La raíz NAS ya no pertenece al montaje configurado")
        if filesystem not in NETWORK_TYPES:
            raise NasUnavailableError(f"El destino ya no está sobre NFS/SMB: {filesystem}")
        stat_root = nas_root if nas_root.exists() else status.mountpoint
        if min_free_bytes:
            stats = os.statvfs(stat_root)
            available = stats.f_bavail * stats.f_frsize
            if available < min_free_bytes:
                raise NasUnavailableError(
                    f"Espacio insuficiente en el NAS: {available // (1024 * 1024)} MiB disponibles"
                )
        if require_write and not self.context.dry_run:
            probe_dir = resolved if resolved.exists() and resolved.is_dir() else nas_root
            probe_dir.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".homelab-write-test-", dir=probe_dir)
            try:
                os.write(fd, b"homelab\n")
                os.fsync(fd)
            finally:
                os.close(fd)
                Path(name).unlink(missing_ok=True)
        return status

    def validate_backup_root(self, root: Path, *, require_write: bool = True) -> NasStatus | None:
        nas_root_raw = str(self.config["storage"].get("nas_root", ""))
        if nas_root_raw:
            nas_root = Path(nas_root_raw).expanduser()
            if self._is_within(root, nas_root):
                return self.require_nas_path(
                    root,
                    require_write=require_write,
                    min_free_bytes=MIN_BACKUP_FREE_BYTES,
                )
        managed_child(root, Path(self.config["local_root"]))
        if root.is_symlink():
            raise ConfigurationError(f"Se rechaza un enlace simbólico como raíz de backup: {root}")
        return None

    def validate_installed_paths(self, paths: dict[str, str], *, require_write: bool = False) -> None:
        """Comprueba que las rutas instaladas siguen en su backend fijado."""
        local_root = Path(self.config["local_root"]).expanduser()
        nas_root_raw = str(self.config["storage"].get("nas_root", ""))
        nas_root = Path(nas_root_raw).expanduser() if nas_root_raw else None
        for resource_id, raw_path in paths.items():
            path = Path(raw_path).expanduser()
            if nas_root and self._is_within(path, nas_root):
                self.require_nas_path(path, require_write=require_write)
                continue
            managed_child(path, local_root)
            if path.is_symlink():
                raise ConfigurationError(f"{resource_id}: se rechaza una ruta persistente simbólica: {path}")
            if not path.exists() or not path.is_dir():
                raise ConfigurationError(f"{resource_id}: no existe el directorio persistente {path}")

    def configure_automatic(self, storage_override: JsonObject | None = None) -> JsonObject:
        storage = dict(storage_override if storage_override is not None else self.config["storage"])
        if storage.get("pinned"):
            return storage
        mounts = self.network_mounts()
        mode = storage.get("mode", "auto")
        if mode == "local" or not mounts:
            storage.update({"active_backend": "local", "pinned": True, "nas_mount": "", "nas_root": ""})
            local_root = Path(self.config["local_root"])
            storage["backup_root"] = str(local_root / "backups")
            return storage
        mount, _filesystem = mounts[0]
        nas_root = mount / "dockers"
        storage.update(
            {
                "active_backend": "nas",
                "pinned": True,
                "nas_mount": str(mount),
                "nas_root": str(nas_root),
                "backup_root": str(nas_root / "backups"),
            }
        )
        return storage

    def resolve_paths(self, app_id: str, catalog: Catalog) -> tuple[dict[str, str], bool]:
        module = catalog.get(app_id)
        app_config = self.config.get("apps", {}).get(app_id, {})
        saved = app_config.get("storage_paths") or {}
        if saved:
            paths = {str(key): str(value) for key, value in saved.items()}
            nas_root = str(self.config["storage"].get("nas_root", ""))
            return paths, bool(
                nas_root
                and any(self._is_within(Path(path), Path(nas_root)) for path in paths.values())
            )
        local_root = Path(self.config["local_root"])
        storage = self.config["storage"]
        backend = storage.get("active_backend", "local")
        nas_root = Path(storage["nas_root"]) if storage.get("nas_root") else None
        paths: dict[str, str] = {}
        uses_nas = False
        for resource in module.storage:
            if resource.preferred == "nas" and resource.network_allowed and backend == "nas" and nas_root and resource.nas:
                path = nas_root / resource.nas
                uses_nas = True
            else:
                path = local_root / app_id / "data" / resource.local
            paths[resource.id] = str(path)
        return paths, uses_nas

    def prepare_paths(self, app_id: str, catalog: Catalog, paths: dict[str, str]) -> None:
        module = catalog.get(app_id)
        local_root = Path(self.config["local_root"])
        nas_root_raw = self.config["storage"].get("nas_root", "")
        nas_root = Path(nas_root_raw) if nas_root_raw else None
        for resource in module.storage:
            path = Path(paths[resource.id])
            if nas_root and self._is_within(path, nas_root):
                managed_child(path, nas_root)
                self.require_nas_path(path)
            else:
                managed_child(path, local_root)
            if not self.context.dry_run:
                path.mkdir(parents=True, exist_ok=True)
            self.apply_permissions(app_id, resource, path)

    def apply_permissions(self, app_id: str, resource, path: Path) -> None:
        if self.context.dry_run or not resource.write_ids:
            if not self.context.dry_run and path.exists():
                os.chmod(path, resource.fallback_mode)
            return
        if shutil.which("setfacl"):
            success = True
            for uid, gid in resource.write_ids:
                result = self.runner.run(
                    ["setfacl", "-m", f"u:{uid}:rwx", "-m", f"g:{gid}:rwx", "-m", f"d:u:{uid}:rwx", "-m", f"d:g:{gid}:rwx", str(path)],
                    check=False,
                )
                success = success and result.returncode == 0
            if success:
                os.chmod(path, 0o2770)
                return
        uid, gid = resource.write_ids[0]
        result = self.runner.run(["sudo", "chown", f"{uid}:{gid}", str(path)], check=False)
        if result.returncode == 0:
            self.runner.run(["sudo", "chmod", "2770", str(path)], check=True)
            return
        if self.context.allow_insecure_permissions:
            os.chmod(path, 0o777)
            if self.logger:
                self.logger.warning("%s/%s: se aplicó 0777 por solicitud explícita", app_id, resource.id)
            return
        raise ConfigurationError(
            f"{app_id}/{resource.id}: no se pudieron aplicar ACL ni propietario en {path}. "
            "Ajusta el NAS o usa --allow-insecure-permissions bajo tu responsabilidad."
        )
