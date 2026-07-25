#!/usr/bin/env python3
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from supply_chain import sha256

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
PREFIX = f"homelab-installer-{VERSION}"
ARTIFACTS = (
    f"{PREFIX}.zip",
    f"{PREFIX}.zip.sha256",
    f"{PREFIX}.tar.gz",
    f"{PREFIX}.tar.gz.sha256",
    f"{PREFIX}.provenance.json",
    "SBOM.cdx.json",
    "SBOM.cdx.json.sha256",
    "SBOM.spdx.json",
    "SBOM.spdx.json.sha256",
)


def build() -> dict[str, str]:
    subprocess.run([sys.executable, str(ROOT / "tools/build_release.py")], check=True, cwd=ROOT)
    return {name: sha256(DIST / name) for name in ARTIFACTS}


def main() -> int:
    first = build()
    second = build()
    if first != second:
        changed = sorted(name for name in ARTIFACTS if first.get(name) != second.get(name))
        print(f"ERROR: construcción no reproducible: {changed}", file=sys.stderr)
        return 1
    print(f"Construcción reproducible: {len(ARTIFACTS)} artefactos idénticos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
