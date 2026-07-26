from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path

from ..errors import BackupError

_CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_backup_path(root: Path, relative: str) -> Path:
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


def regular_backup_files(root: Path) -> dict[str, Path]:
    if root.is_symlink() or not root.is_dir():
        raise BackupError(f"El backup no es un directorio regular: {root}")
    result: dict[str, Path] = {}
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in list(directories):
            path = current_path / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise BackupError(
                    f"El backup contiene un enlace simbólico: {path.relative_to(root)}"
                )
            if not stat.S_ISDIR(mode):
                raise BackupError(
                    f"El backup contiene una entrada especial: {path.relative_to(root)}"
                )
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
    files = regular_backup_files(root)
    entries = [
        f"{sha256_file(path)}  {relative}"
        for relative, path in sorted(files.items())
    ]
    checksum_file = root / "SHA256SUMS"
    checksum_file.write_text("\n".join(entries) + ("\n" if entries else ""), encoding="utf-8")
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
        path = safe_backup_path(root, relative)
        if path.is_symlink() or not path.is_file() or not stat.S_ISREG(path.lstat().st_mode):
            raise BackupError(f"Fichero de backup inválido: {relative}")
        expected_paths[relative] = expected
    actual = regular_backup_files(root)
    if set(actual) != set(expected_paths):
        missing = sorted(set(expected_paths) - set(actual))
        extra = sorted(set(actual) - set(expected_paths))
        raise BackupError(
            "Contenido distinto del manifiesto de checksums; "
            f"faltan={missing}, sobran={extra}"
        )
    for relative, path in actual.items():
        if sha256_file(path) != expected_paths[relative]:
            raise BackupError(f"Checksum incorrecto: {relative}")
