#!/usr/bin/env python3
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

try:  # Importable both as ``tools.generate_provenance`` and as a script.
    from tools.supply_chain import sha256
except ModuleNotFoundError:  # pragma: no cover - script execution path
    from supply_chain import sha256

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
PREFIX = f"homelab-installer-{VERSION}"
EPOCH = int(os.environ.get("SOURCE_DATE_EPOCH", "1767225600"))


def _iso8601(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def _lock_digests(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for name in ("requirements.lock", "requirements-dev.lock"):
        path = root / name
        if path.is_file():
            result[name] = sha256(path)
    return result


def generate_provenance(*, root: Path = ROOT, dist: Path = DIST) -> Path:
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    prefix = f"homelab-installer-{version}"
    output = dist / f"{prefix}.provenance.json"
    dist.mkdir(parents=True, exist_ok=True)

    subjects = []
    for path in sorted(dist.iterdir(), key=lambda item: item.name):
        if not path.is_file() or path == output or path.name.endswith(".provenance.json"):
            continue
        subjects.append({"name": path.name, "digest": {"sha256": sha256(path)}})
    if not subjects:
        raise RuntimeError("No hay artefactos de release para generar la procedencia")

    timestamp = _iso8601(EPOCH)
    statement = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": subjects,
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://homelab.local/build-types/reproducible-release/v1",
                "externalParameters": {
                    "project": "homelab-installer",
                    "version": version,
                    "sourceDateEpoch": EPOCH,
                },
                "internalParameters": {"locks": _lock_digests(root)},
                "resolvedDependencies": [],
            },
            "runDetails": {
                "builder": {"id": "https://homelab.local/tools/build_release.py"},
                "metadata": {
                    "invocationId": f"homelab-installer-{version}-{EPOCH}",
                    "startedOn": timestamp,
                    "finishedOn": timestamp,
                },
                "byproducts": [],
            },
        },
    }
    output.write_text(
        json.dumps(statement, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return output


def main() -> int:
    print(generate_provenance())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
