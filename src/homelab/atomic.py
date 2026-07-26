from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

from .paths import ensure_not_symlink
from .types import JsonValue


def _sync_directory(path: Path) -> None:
    directory_fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def atomic_write_bytes(path: Path, content: bytes, *, mode: int = 0o600) -> None:
    ensure_not_symlink(path, label="fichero gestionado")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
        _sync_directory(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def atomic_write_text(
    path: Path,
    content: str,
    *,
    mode: int = 0o600,
    encoding: str = "utf-8",
) -> None:
    atomic_write_bytes(path, content.encode(encoding), mode=mode)


def atomic_write_json(
    path: Path,
    data: Mapping[str, JsonValue],
    *,
    mode: int = 0o600,
) -> None:
    content = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    atomic_write_text(path, content, mode=mode)


def atomic_write_secret(
    path: Path,
    content: str | bytes,
    *,
    encoding: str = "utf-8",
) -> None:
    """Write a secret atomically with owner-only permissions."""
    payload = content.encode(encoding) if isinstance(content, str) else content
    atomic_write_bytes(path, payload, mode=0o600)
