#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from supply_chain import sha256, write_json

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
PREFIX = f"homelab-installer-{VERSION}"
EPOCH = int(os.environ.get("SOURCE_DATE_EPOCH", "1767225600"))


def generate_provenance() -> Path:
    subjects = []
    for name in (
        f"{PREFIX}.zip",
        f"{PREFIX}.tar.gz",
        "SBOM.cdx.json",
        "SBOM.spdx.json",
    ):
        path = DIST / name
        if not path.is_file():
            raise FileNotFoundError(path)
        subjects.append({"name": name, "digest": {"sha256": sha256(path)}})

    payload = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": subjects,
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": (
                    "https://github.com/chus87/HomeLab/"
                    "build-types/reproducible-release/v1"
                ),
                "externalParameters": {
                    "version": VERSION,
                    "sourceDateEpoch": EPOCH,
                },
                "internalParameters": {"builder": "tools/build_release.py"},
                "resolvedDependencies": [
                    {
                        "uri": "requirements.lock",
                        "digest": {"sha256": sha256(ROOT / "requirements.lock")},
                    },
                    {
                        "uri": "requirements-dev.lock",
                        "digest": {"sha256": sha256(ROOT / "requirements-dev.lock")},
                    },
                ],
            },
            "runDetails": {
                "builder": {
                    "id": "https://github.com/chus87/HomeLab/tools/build_release.py"
                },
                "metadata": {"invocationId": f"local-reproducible-{VERSION}"},
            },
        },
    }
    destination = DIST / f"{PREFIX}.provenance.json"
    write_json(destination, payload)
    return destination


def main() -> int:
    print(generate_provenance())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
