#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True

from supply_chain import sha256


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


def read_sums(root: Path) -> dict[str, str]:
    sums = root / "SHA256SUMS.txt"
    if not sums.is_file():
        raise RuntimeError("Falta SHA256SUMS.txt")
    result: dict[str, str] = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        if relative in result:
            raise RuntimeError(f"Checksum duplicado: {relative}")
        result[relative] = expected
    return result


def verify_internal(root: Path) -> None:
    sums = read_sums(root)
    for relative, expected in sums.items():
        path = root / relative
        if not path.is_file() or sha256(path) != expected:
            raise RuntimeError(f"Checksum incorrecto: {relative}")
    manifest_path = root / "RELEASE-MANIFEST.json"
    if not manifest_path.is_file():
        raise RuntimeError("Falta RELEASE-MANIFEST.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_entries = {item["path"]: item for item in manifest.get("files", [])}
    if set(manifest_entries) != set(sums):
        raise RuntimeError("RELEASE-MANIFEST.json no coincide con SHA256SUMS.txt")
    for relative, item in manifest_entries.items():
        path = root / relative
        if item.get("sha256") != sums[relative] or item.get("size") != path.stat().st_size:
            raise RuntimeError(f"Entrada de manifiesto incorrecta: {relative}")
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name not in {"SHA256SUMS.txt", "RELEASE-MANIFEST.json"}
    }
    if actual != set(sums):
        extra = sorted(actual - set(sums))
        missing = sorted(set(sums) - actual)
        raise RuntimeError(f"Contenido no inventariado; extra={extra}, missing={missing}")


def verify_sbom(root: Path) -> None:
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    cdx = json.loads((root / "SBOM.cdx.json").read_text(encoding="utf-8"))
    if cdx.get("bomFormat") != "CycloneDX" or cdx.get("specVersion") != "1.6":
        raise RuntimeError("SBOM CycloneDX inválido")
    if cdx.get("metadata", {}).get("component", {}).get("version") != version:
        raise RuntimeError("SBOM CycloneDX no corresponde a la release")
    spdx = json.loads((root / "SBOM.spdx.json").read_text(encoding="utf-8"))
    if spdx.get("spdxVersion") != "SPDX-2.3" or spdx.get("name") != f"homelab-installer-{version}":
        raise RuntimeError("SBOM SPDX inválido")


def verify_external(archive: Path) -> None:
    checksum = archive.with_name(archive.name + ".sha256")
    if not checksum.exists():
        return
    expected, filename = checksum.read_text(encoding="utf-8").strip().split("  ", 1)
    if filename != archive.name or expected != sha256(archive):
        raise RuntimeError("Checksum externo incorrecto")


def run_checks(root: Path) -> None:
    environment = os.environ.copy()
    environment["HOMELAB_ALLOW_RELEASE_ARTIFACTS"] = "1"
    subprocess.run(
        [sys.executable, str(root / "tools/verify_dependency_lock.py")],
        check=True,
        cwd=root,
        env=environment,
    )
    subprocess.run(
        [sys.executable, str(root / "tools/check_action_pins.py")],
        check=True,
        cwd=root,
        env=environment,
    )
    subprocess.run(
        [sys.executable, str(root / "tools/validate.py")],
        check=True,
        cwd=root,
        env=environment,
    )
    scripts = list(root.rglob("*.sh"))
    for script in scripts:
        subprocess.run(["bash", "-n", str(script)], check=True, env=environment)
    subprocess.run(
        [str(root / "tests/validate.sh"), "fast"],
        check=True,
        cwd=root,
        env=environment,
    )


def main() -> int:
    if len(sys.argv) != 2:
        print("Uso: verify_release.py ARCHIVO", file=sys.stderr)
        return 2
    archive = Path(sys.argv[1]).resolve()
    verify_external(archive)
    with tempfile.TemporaryDirectory(prefix="homelab-release-") as tmp:
        temp = Path(tmp)
        extract(archive, temp)
        roots = [p for p in temp.iterdir() if p.is_dir()]
        if len(roots) != 1:
            raise RuntimeError("La release debe contener una única carpeta raíz")
        verify_internal(roots[0])
        verify_sbom(roots[0])
        run_checks(roots[0])
    print(f"Release verificada: {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
