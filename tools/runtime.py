#!/usr/bin/env python3
"""Dependency-free helpers invoked by Bash hooks."""
from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path


def parse_dotenv(path: Path) -> dict[str, str]:
    """Parse a conservative KEY=VALUE subset without shell evaluation."""
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for line_number, raw in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        1,
    ):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ValueError(f"{path}:{line_number}: expected KEY=VALUE")

        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "A").isalnum() or key[0].isdigit():
            raise ValueError(
                f"{path}:{line_number}: invalid variable name {key!r}"
            )

        raw_value = raw_value.strip()
        if not raw_value:
            values[key] = ""
            continue
        try:
            parts = shlex.split(raw_value, comments=False, posix=True)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
        if len(parts) > 1:
            raise ValueError(
                f"{path}:{line_number}: unquoted whitespace is not accepted"
            )
        values[key] = parts[0] if parts else ""
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description="Read a dotenv value safely")
    parser.add_argument("file", type=Path)
    parser.add_argument("key")
    args = parser.parse_args()
    try:
        value = parse_dotenv(args.file).get(args.key)
    except (OSError, ValueError) as exc:
        print(f"runtime helper: {exc}", file=sys.stderr)
        return 2
    if value is None:
        return 1
    print(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
