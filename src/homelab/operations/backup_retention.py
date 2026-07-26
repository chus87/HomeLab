from __future__ import annotations

import json
import re
import shutil
import stat
from datetime import datetime, timezone
from pathlib import Path

from ..errors import BackupError
from ..paths import managed_child

_BACKUP_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-[0-9a-f]{8}$")


def _managed_backup(root: Path, item: Path) -> tuple[datetime, Path] | None:
    if item.is_symlink() or not _BACKUP_ID_RE.fullmatch(item.name):
        return None
    try:
        mode = item.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(mode):
        return None
    manifest = item / "manifest.json"
    checksums = item / "SHA256SUMS"
    if manifest.is_symlink() or checksums.is_symlink():
        return None
    if not manifest.is_file() or not checksums.is_file():
        return None
    try:
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or metadata.get("backup_id") != item.name:
            return None
        created_at = datetime.fromisoformat(str(metadata["created_at"]))
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return created_at, item


def prune_filesystem_backups(root: Path, keep: int) -> None:
    """Elimina únicamente backups gestionados y nunca entradas ambiguas o simbólicas."""
    if keep < 1:
        raise BackupError("La retención debe conservar al menos un backup")
    backups = [
        candidate
        for item in root.iterdir()
        if (candidate := _managed_backup(root, item)) is not None
    ]
    ordered = [
        item
        for _created_at, item in sorted(
            backups,
            key=lambda entry: (entry[0], entry[1].name),
            reverse=True,
        )
    ]
    resolved_root = root.resolve(strict=True)
    for old in ordered[keep:]:
        managed_child(old, root)
        if old.parent.resolve(strict=True) != resolved_root or old.is_symlink():
            raise BackupError(f"Backup inseguro durante la retención: {old}")
        shutil.rmtree(old)
