#!/usr/bin/env python3
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True

from supply_chain import load_all_locks

ROOT = Path(__file__).resolve().parents[1]


def normalized(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def direct_dependency_names() -> set[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    names: set[str] = set()
    for requirement in data["project"].get("dependencies", []):
        match = re.match(r"([A-Za-z0-9_.-]+)", requirement)
        if match:
            names.add(normalized(match.group(1)))
    return names


def main() -> int:
    try:
        runtime, dev = load_all_locks(ROOT)
        runtime_names = [item.normalized_name for item in runtime]
        dev_names = [item.normalized_name for item in dev]
        duplicates = sorted({name for name in runtime_names if runtime_names.count(name) > 1})
        duplicates += sorted({name for name in dev_names if dev_names.count(name) > 1})
        if duplicates:
            raise ValueError(f"Dependencias duplicadas: {sorted(set(duplicates))}")
        missing_direct = sorted(direct_dependency_names() - set(runtime_names))
        if missing_direct:
            raise ValueError(f"Dependencias directas ausentes del lock runtime: {missing_direct}")
        required_dev = {"coverage", "pytest", "pytest-cov", "pluggy", "iniconfig"}
        missing_dev = sorted(required_dev - set(dev_names))
        if missing_dev:
            raise ValueError(f"Dependencias de prueba ausentes: {missing_dev}")
        if "typing-extensions" not in runtime_names:
            raise ValueError("Falta typing_extensions para Python 3.11/3.12")
    except (OSError, ValueError, KeyError, tomllib.TOMLDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Locks verificados: {len(runtime)} runtime, {len(dev)} desarrollo")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
