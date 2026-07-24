#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_destination(root: Path, name: str) -> Path:
    destination = (root / name).resolve()
    if destination != root.resolve() and root.resolve() not in destination.parents:
        raise RuntimeError(f"Ruta insegura en el archivo: {name}")
    return destination


def extract(archive: Path, root: Path) -> None:
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                destination = safe_destination(root, info.filename)
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, destination.open("wb") as target:
                    shutil.copyfileobj(source, target)
                mode = (info.external_attr >> 16) & 0o7777
                if mode:
                    destination.chmod(mode)
    elif archive.name.endswith(".tar.gz"):
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf.getmembers():
                safe_destination(root, member.name)
                if member.issym() or member.islnk():
                    raise RuntimeError("La release no debe contener enlaces")
            tf.extractall(root, filter="data")
    else:
        raise RuntimeError("Formato no soportado")


def verify_internal(root: Path) -> None:
    sums = root / "SHA256SUMS.txt"
    if not sums.is_file():
        raise RuntimeError("Falta SHA256SUMS.txt")
    for line in sums.read_text(encoding="utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        path = root / relative
        if not path.is_file() or sha256(path) != expected:
            raise RuntimeError(f"Checksum incorrecto: {relative}")


def run_checks(root: Path) -> None:
    subprocess.run(["python3", str(root / "tools/validate.py")], check=True, cwd=root)
    scripts = list(root.rglob("*.sh"))
    for script in scripts:
        subprocess.run(["bash", "-n", str(script)], check=True)
    subprocess.run([str(root / "tests/validate.sh"), "fast"], check=True, cwd=root)


def main() -> int:
    if len(sys.argv) != 2:
        print("Uso: verify_release.py ARCHIVO", file=sys.stderr)
        return 2
    archive = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="homelab-release-") as tmp:
        temp = Path(tmp)
        extract(archive, temp)
        roots = [p for p in temp.iterdir() if p.is_dir()]
        if len(roots) != 1:
            raise RuntimeError("La release debe contener una única carpeta raíz")
        verify_internal(roots[0])
        run_checks(roots[0])
    print(f"Release verificada: {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
