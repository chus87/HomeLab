#!/usr/bin/env python3
"""Small, dependency-free runtime helpers used by the Bash core.

The commands intentionally return machine-readable output and avoid executing
configuration files as shell code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

RUNTIME_MODULE_FILES = (
    "app.json",
    "versions.json",
    "compose.yaml",
    "nginx-advanced.conf",
)
RUNTIME_MODULE_DIRS = ("hooks", "migrations")


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def dotenv_parse(path: Path) -> dict[str, str]:
    """Parse a conservative KEY=VALUE dotenv subset without shell evaluation."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ValueError(f"{path}:{number}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "A").isalnum() or key[0].isdigit():
            raise ValueError(f"{path}:{number}: invalid variable name {key!r}")
        value = value.strip()
        if value:
            try:
                parts = shlex.split(value, comments=False, posix=True)
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
            if len(parts) > 1:
                raise ValueError(
                    f"{path}:{number}: unquoted whitespace is not accepted"
                )
            value = parts[0] if parts else ""
        values[key] = value
    return values


def runtime_files(module_dir: Path) -> Iterable[Path]:
    for name in RUNTIME_MODULE_FILES:
        path = module_dir / name
        if path.is_file():
            yield path
    for dirname in RUNTIME_MODULE_DIRS:
        root = module_dir / dirname
        if root.is_dir():
            yield from sorted(path for path in root.rglob("*") if path.is_file())


def module_checksum(module_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(runtime_files(module_dir), key=lambda item: item.as_posix()):
        relative = path.relative_to(module_dir).as_posix().encode()
        digest.update(relative)
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
        digest.update(b"\0")
    return digest.hexdigest()


def app_descriptors(apps_dir: Path) -> dict[str, dict[str, Any]]:
    descriptors: dict[str, dict[str, Any]] = {}
    for path in apps_dir.glob("*/app.json"):
        data = load_json(path)
        app_id = str(data.get("id", path.parent.name))
        descriptors[app_id] = data
    return descriptors


def topological_order(
    apps_dir: Path, selected: Iterable[str], *, include_dependencies: bool = False
) -> list[str]:
    descriptors = app_descriptors(apps_dir)
    requested = {item for item in selected if item}
    missing = requested.difference(descriptors)
    if missing:
        raise ValueError(f"unknown applications: {', '.join(sorted(missing))}")

    closure = set(requested)
    if include_dependencies:
        pending = list(requested)
        while pending:
            app_id = pending.pop()
            required = descriptors[app_id].get("dependencies", {}).get("required", [])
            for dependency in required:
                if dependency not in descriptors:
                    raise ValueError(f"{app_id} requires unknown application {dependency}")
                if dependency not in closure:
                    closure.add(dependency)
                    pending.append(dependency)

    indegree = {app_id: 0 for app_id in closure}
    edges: dict[str, set[str]] = defaultdict(set)
    for app_id in closure:
        for dependency in descriptors[app_id].get("dependencies", {}).get(
            "required", []
        ):
            if dependency in closure and app_id not in edges[dependency]:
                edges[dependency].add(app_id)
                indegree[app_id] += 1

    def sort_key(app_id: str) -> tuple[int, str, str]:
        data = descriptors[app_id]
        return (int(data.get("order", 9999)), str(data.get("name", "")), app_id)

    ready = sorted((app for app, degree in indegree.items() if degree == 0), key=sort_key)
    result: list[str] = []
    while ready:
        app_id = ready.pop(0)
        result.append(app_id)
        for child in sorted(edges.get(app_id, ()), key=sort_key):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort(key=sort_key)
    if len(result) != len(closure):
        cyclic = sorted(app for app, degree in indegree.items() if degree > 0)
        raise ValueError(f"dependency cycle involving: {', '.join(cyclic)}")
    # The caller may only want the requested set, but dependencies are always
    # useful when ordering selected applications. Keep the complete closure.
    return result


def cmd_dotenv_get(args: argparse.Namespace) -> int:
    values = dotenv_parse(Path(args.file))
    value = values.get(args.key)
    if value is None:
        return 1
    print(value)
    return 0


def cmd_dotenv_json(args: argparse.Namespace) -> int:
    print(json.dumps(dotenv_parse(Path(args.file)), sort_keys=True))
    return 0


def cmd_checksum(args: argparse.Namespace) -> int:
    print(module_checksum(Path(args.module_dir)))
    return 0


def cmd_toposort(args: argparse.Namespace) -> int:
    selected = [line.strip() for line in sys.stdin if line.strip()]
    for app_id in topological_order(
        Path(args.apps_dir), selected, include_dependencies=args.include_dependencies
    ):
        print(app_id)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    dotenv_get_parser = subparsers.add_parser("dotenv-get")
    dotenv_get_parser.add_argument("file")
    dotenv_get_parser.add_argument("key")
    dotenv_get_parser.set_defaults(func=cmd_dotenv_get)

    dotenv_json_parser = subparsers.add_parser("dotenv-json")
    dotenv_json_parser.add_argument("file")
    dotenv_json_parser.set_defaults(func=cmd_dotenv_json)

    checksum_parser = subparsers.add_parser("module-checksum")
    checksum_parser.add_argument("module_dir")
    checksum_parser.set_defaults(func=cmd_checksum)

    topological_parser = subparsers.add_parser("toposort")
    topological_parser.add_argument("apps_dir")
    topological_parser.add_argument("--include-dependencies", action="store_true")
    topological_parser.set_defaults(func=cmd_toposort)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return int(args.func(args))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"runtime helper: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
