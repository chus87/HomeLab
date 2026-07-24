#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import stat
import tarfile
from pathlib import Path, PurePosixPath


def fail(message: str) -> None:
    raise SystemExit(f"Restauración rechazada: {message}")


def safe_member_name(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if not name or path.is_absolute() or ".." in path.parts:
        fail(f"ruta insegura en archivo: {name!r}")
    return path


def validate_tar(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        fail(f"archivo no regular: {path}")
    seen: set[str] = set()
    try:
        with tarfile.open(path, "r:*") as archive:
            for member in archive.getmembers():
                normalized = safe_member_name(member.name).as_posix()
                if normalized in seen:
                    fail(f"entrada duplicada: {normalized}")
                seen.add(normalized)
                if member.issym() or member.islnk():
                    fail(f"enlaces no permitidos: {normalized}")
                if member.isdev() or member.isfifo():
                    fail(f"dispositivo/FIFO no permitido: {normalized}")
                if not (member.isfile() or member.isdir()):
                    fail(f"tipo de entrada no permitido: {normalized}")
    except (tarfile.TarError, OSError) as exc:
        fail(f"archivo TAR inválido: {exc}")


def validate_tree(root: Path) -> None:
    if root.is_symlink() or not root.is_dir():
        fail(f"árbol no válido: {root}")
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in directories + files:
            path = current_path / name
            mode = path.lstat().st_mode
            relative = path.relative_to(root)
            if stat.S_ISLNK(mode):
                fail(f"enlace simbólico no permitido: {relative}")
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                fail(f"entrada especial no permitida: {relative}")


def resolve_under(root: Path, relative: str) -> None:
    base = root.resolve(strict=True)
    candidate_text = relative[1:] if relative.startswith("/") else relative
    candidate = base / safe_member_name(candidate_text)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(base)
    except (OSError, ValueError) as exc:
        fail(f"origen externo fuera del snapshot: {relative} ({exc})")
    print(resolved)


def validate_target(storage_json: str, target: Path) -> None:
    try:
        data = json.loads(storage_json)
    except json.JSONDecodeError as exc:
        fail(f"HOMELAB_APP_STORAGE_JSON inválido: {exc}")
    if not isinstance(data, dict):
        fail("HOMELAB_APP_STORAGE_JSON debe ser un objeto")
    resolved = target.resolve(strict=False)
    allowed = {Path(str(value)).resolve(strict=False) for value in data.values()}
    if resolved not in allowed:
        fail(f"destino no declarado por el módulo: {target}")
    if str(resolved) == "/":
        fail("el destino no puede ser la raíz")


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    tar = sub.add_parser("tar")
    tar.add_argument("path", type=Path)
    tree = sub.add_parser("tree")
    tree.add_argument("path", type=Path)
    resolve = sub.add_parser("resolve")
    resolve.add_argument("root", type=Path)
    resolve.add_argument("relative")
    target = sub.add_parser("target")
    target.add_argument("storage_json")
    target.add_argument("path", type=Path)
    args = parser.parse_args()
    if args.command == "tar":
        validate_tar(args.path)
    elif args.command == "tree":
        validate_tree(args.path)
    elif args.command == "resolve":
        resolve_under(args.root, args.relative)
    elif args.command == "target":
        validate_target(args.storage_json, args.path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
