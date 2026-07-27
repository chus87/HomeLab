from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..errors import ValidationError
from ..types import JsonObject
from .typed_compose import EnvironmentFileFormat, EnvironmentFileReference

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SECRET_RE = re.compile(r"(?:PASSWORD|PASSWD|TOKEN|SECRET|API_KEY|PRIVATE_KEY|ENCRYPTION_KEY)$")


@dataclass(frozen=True, slots=True)
class EnvironmentFileSnapshot:
    reference: EnvironmentFileReference
    source_path: Path
    sha256: str
    variable_names: tuple[str, ...]
    secret_names: tuple[str, ...]
    insecure_permissions: bool

    def to_mapping(self) -> JsonObject:
        return {
            **self.reference.to_mapping(),
            "source_path": str(self.source_path),
            "sha256": self.sha256,
            "variable_names": list(self.variable_names),
            "secret_names": list(self.secret_names),
            "insecure_permissions": self.insecure_permissions,
        }


@dataclass(frozen=True, slots=True)
class EnvironmentBundle:
    files: tuple[EnvironmentFileSnapshot, ...]
    values: dict[str, str]

    @property
    def secret_names(self) -> frozenset[str]:
        return frozenset(name for item in self.files for name in item.secret_names)

    def to_mapping(self) -> JsonObject:
        return {
            "files": [item.to_mapping() for item in self.files],
            "value_names": sorted(self.values),
            "secret_names": sorted(self.secret_names),
        }


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1]
    if len(value) >= 2 and value[0] == value[-1] == '"':
        body = value[1:-1]
        return bytes(body, "utf-8").decode("unicode_escape")
    return value


def parse_environment_file(content: str, *, raw: bool = False) -> dict[str, str]:
    result: dict[str, str] = {}
    for line_number, source_line in enumerate(content.splitlines(), start=1):
        line = source_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or not _NAME_RE.fullmatch(name):
            raise ValidationError(f"Línea {line_number}: entrada no válida en el fichero de entorno")
        rendered = value if raw else value.strip()
        if not raw and rendered and rendered[0] not in {'"', "'"}:
            rendered = rendered.split(" #", 1)[0].rstrip()
        result[name] = rendered if raw else _unquote(rendered)
    return result


class EnvironmentFileResolver:
    def __init__(self, *, maximum_bytes: int = 1024 * 1024) -> None:
        self.maximum_bytes = maximum_bytes

    @staticmethod
    def _safe_path(root: Path, relative: str) -> Path:
        candidate = root / relative
        if candidate.is_symlink():
            raise ValidationError(f"El fichero de entorno no puede ser un enlace simbólico: {relative}")
        resolved_root = root.resolve()
        resolved = candidate.resolve(strict=False)
        if resolved != resolved_root and resolved_root not in resolved.parents:
            raise ValidationError(f"El fichero de entorno sale del directorio permitido: {relative}")
        return candidate

    def resolve(
        self,
        references: tuple[EnvironmentFileReference, ...],
        *,
        root: Path,
    ) -> EnvironmentBundle:
        snapshots: list[EnvironmentFileSnapshot] = []
        combined: dict[str, str] = {}
        for reference in references:
            path = self._safe_path(root, reference.path)
            if not path.exists():
                if reference.required:
                    raise ValidationError(f"Falta el fichero de entorno obligatorio: {path}")
                continue
            if not path.is_file():
                raise ValidationError(f"La ruta de entorno no es un archivo regular: {path}")
            content = path.read_bytes()
            if len(content) > self.maximum_bytes:
                raise ValidationError(f"El fichero de entorno supera {self.maximum_bytes} bytes: {path}")
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValidationError(f"El fichero de entorno no es UTF-8: {path}") from exc
            values = parse_environment_file(text, raw=reference.format is EnvironmentFileFormat.RAW)
            combined.update(values)
            mode = os.stat(path, follow_symlinks=False).st_mode & 0o777
            secret_names = tuple(sorted(name for name in values if _SECRET_RE.search(name)))
            snapshots.append(EnvironmentFileSnapshot(
                reference=reference,
                source_path=path.resolve(),
                sha256=hashlib.sha256(content).hexdigest(),
                variable_names=tuple(sorted(values)),
                secret_names=secret_names,
                insecure_permissions=bool(mode & 0o077 and secret_names),
            ))
        return EnvironmentBundle(tuple(snapshots), combined)
