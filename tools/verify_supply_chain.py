#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from supply_chain import sha256

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
PREFIX = f"homelab-installer-{VERSION}"


def run(script: str) -> None:
    subprocess.run([sys.executable, str(ROOT / "tools" / script)], cwd=ROOT, check=True)


def verify_sbom(path: Path, kind: str) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    if kind == "cyclonedx":
        if data.get("bomFormat") != "CycloneDX" or data.get("specVersion") != "1.6":
            raise RuntimeError("SBOM CycloneDX inválido")
        if data.get("metadata", {}).get("component", {}).get("version") != VERSION:
            raise RuntimeError("Versión incorrecta en SBOM CycloneDX")
        if not data.get("components"):
            raise RuntimeError("SBOM CycloneDX sin componentes")
    else:
        if data.get("spdxVersion") != "SPDX-2.3" or data.get("name") != f"homelab-installer-{VERSION}":
            raise RuntimeError("SBOM SPDX inválido")
        if not data.get("packages"):
            raise RuntimeError("SBOM SPDX sin paquetes")


def verify_external_checksum(path: Path) -> None:
    checksum = path.with_name(path.name + ".sha256")
    expected, filename = checksum.read_text(encoding="utf-8").strip().split("  ", 1)
    if filename != path.name or expected != sha256(path):
        raise RuntimeError(f"Checksum externo inválido: {path.name}")


def verify_provenance(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("_type") != "https://in-toto.io/Statement/v1":
        raise RuntimeError("Procedencia in-toto inválida")
    subjects = {item["name"]: item["digest"]["sha256"] for item in data.get("subject", [])}
    for name, digest in subjects.items():
        target = ROOT / "dist" / name
        if not target.is_file() or sha256(target) != digest:
            raise RuntimeError(f"Subject de procedencia inválido: {name}")


def main() -> int:
    try:
        run("verify_dependency_lock.py")
        run("check_action_pins.py")
        run("generate_sbom.py")
        verify_sbom(ROOT / "SBOM.cdx.json", "cyclonedx")
        verify_sbom(ROOT / "SBOM.spdx.json", "spdx")
        dist = ROOT / "dist"
        if dist.is_dir() and (dist / f"{PREFIX}.zip").exists():
            for name in (f"{PREFIX}.zip", f"{PREFIX}.tar.gz"):
                verify_external_checksum(dist / name)
            verify_sbom(dist / "SBOM.cdx.json", "cyclonedx")
            verify_sbom(dist / "SBOM.spdx.json", "spdx")
            verify_provenance(dist / f"{PREFIX}.provenance.json")
    except (OSError, ValueError, KeyError, json.JSONDecodeError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print("Cadena de suministro verificada")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
