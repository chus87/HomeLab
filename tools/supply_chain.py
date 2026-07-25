#!/usr/bin/env python3
"""Utilidades deterministas para locks, SBOM y procedencia."""
from __future__ import annotations

import hashlib
import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

HASH_RE = re.compile(r"--hash=sha256:([0-9a-f]{64})$")
PIN_RE = re.compile(r"^([A-Za-z0-9_.-]+)==([^\s;]+)$")
IMAGE_RE = re.compile(r"^\s*image:\s*[\"']?([^\"'#\s]+)[\"']?\s*(?:#.*)?$", re.MULTILINE)
DEFAULT_VAR_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*:-([^}]+)\}")
PLAIN_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class LockedRequirement:
    name: str
    version: str
    hashes: tuple[str, ...]
    source: str

    @property
    def normalized_name(self) -> str:
        return re.sub(r"[-_.]+", "-", self.name).lower()

    @property
    def purl(self) -> str:
        return f"pkg:pypi/{quote(self.normalized_name)}@{quote(self.version)}"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def logical_lines(path: Path) -> list[str]:
    result: list[str] = []
    pending = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        pending = f"{pending} {stripped}".strip()
        if pending.endswith("\\"):
            pending = pending[:-1].rstrip()
            continue
        result.append(pending)
        pending = ""
    if pending:
        result.append(pending)
    return result


def parse_lock(path: Path, *, allow_includes: bool = True) -> tuple[list[LockedRequirement], list[str]]:
    requirements: list[LockedRequirement] = []
    includes: list[str] = []
    for line in logical_lines(path):
        tokens = shlex.split(line)
        if not tokens:
            continue
        if tokens[0] in {"-r", "--requirement"}:
            if not allow_includes or len(tokens) != 2:
                raise ValueError(f"Inclusión no permitida o inválida en {path}: {line}")
            includes.append(tokens[1])
            continue
        if any(token.startswith(("--index-url", "--extra-index-url", "--find-links")) for token in tokens):
            raise ValueError(f"Índice externo no permitido en {path}: {line}")
        match = PIN_RE.fullmatch(tokens[0])
        if not match:
            raise ValueError(f"Dependencia no fijada con == en {path}: {tokens[0]}")
        hashes: list[str] = []
        for token in tokens[1:]:
            hash_match = HASH_RE.fullmatch(token)
            if not hash_match:
                raise ValueError(f"Opción no permitida en {path}: {token}")
            hashes.append(hash_match.group(1))
        if not hashes:
            raise ValueError(f"Dependencia sin hash en {path}: {tokens[0]}")
        requirements.append(
            LockedRequirement(match.group(1), match.group(2), tuple(sorted(set(hashes))), path.name)
        )
    return requirements, includes


def load_all_locks(root: Path) -> tuple[list[LockedRequirement], list[LockedRequirement]]:
    runtime, runtime_includes = parse_lock(root / "requirements.lock")
    if runtime_includes:
        raise ValueError("requirements.lock no puede incluir otros ficheros")
    dev, dev_includes = parse_lock(root / "requirements-dev.lock")
    if dev_includes != ["requirements.lock"]:
        raise ValueError("requirements-dev.lock debe incluir exactamente requirements.lock")
    return runtime, dev


def resolve_image_template(reference: str) -> str:
    reference = DEFAULT_VAR_RE.sub(lambda match: match.group(1), reference)
    return PLAIN_VAR_RE.sub(lambda match: f"<{match.group(1)}>", reference)


def docker_components(root: Path) -> list[dict[str, str]]:
    components: dict[tuple[str, str], dict[str, str]] = {}
    for compose in sorted((root / "apps").glob("*/compose.yaml")):
        app_id = compose.parent.name
        for raw_reference in IMAGE_RE.findall(compose.read_text(encoding="utf-8")):
            reference = resolve_image_template(raw_reference)
            key = (app_id, reference)
            components[key] = {
                "app": app_id,
                "reference": reference,
                "purl": f"pkg:docker/{quote(reference, safe='/@:<>.-')}?repository_url=docker.io",
            }
    return [components[key] for key in sorted(components)]


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
