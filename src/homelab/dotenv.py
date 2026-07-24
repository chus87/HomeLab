from __future__ import annotations

import re
import shlex
from pathlib import Path

from .errors import ValidationError

_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ValidationError(f"{path}:{line_number}: se esperaba KEY=VALUE")
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not _KEY.fullmatch(key):
            raise ValidationError(f"{path}:{line_number}: variable no válida {key!r}")
        raw_value = raw_value.strip()
        if not raw_value:
            values[key] = ""
            continue
        try:
            parsed = shlex.split(raw_value, comments=False, posix=True)
        except ValueError as exc:
            raise ValidationError(f"{path}:{line_number}: {exc}") from exc
        if len(parsed) > 1:
            raise ValidationError(f"{path}:{line_number}: espacios sin comillas")
        values[key] = parsed[0] if parsed else ""
    return values


def quote_dotenv(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'
