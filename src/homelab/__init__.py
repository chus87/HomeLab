from __future__ import annotations

import os
from pathlib import Path


def _version() -> str:
    candidates = []
    if os.environ.get("HOMELAB_ROOT"):
        candidates.append(Path(os.environ["HOMELAB_ROOT"]) / "VERSION")
    candidates.extend(
        [
            Path(__file__).resolve().parents[2] / "VERSION",
            Path(__file__).resolve().parents[3] / "VERSION",
        ]
    )
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
    return "6.0.0"


__version__ = _version()
