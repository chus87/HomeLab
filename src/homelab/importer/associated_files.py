from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from ..errors import ValidationError
from ..types import JsonObject


class AssociatedFileKind(StrEnum):
    CONFIG = "config"
    SECRET = "secret"
    BUILD = "build"
    INCLUDE = "include"
    LABEL = "label"


def _hash_file(path: Path) -> tuple[str, int]:
    if path.is_symlink() or not path.is_file():
        raise ValidationError(f"El archivo asociado no es un archivo regular: {path}")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _hash_directory(path: Path) -> tuple[str, int, int]:
    if path.is_symlink() or not path.is_dir():
        raise ValidationError(f"El archivo asociado no es un directorio normal: {path}")
    digest = hashlib.sha256()
    size = 0
    count = 0
    for item in sorted(path.rglob("*")):
        if item.is_symlink():
            raise ValidationError(f"El directorio asociado contiene un enlace simbólico: {item}")
        if item.is_dir():
            continue
        if not item.is_file():
            raise ValidationError(f"El directorio asociado contiene una entrada especial: {item}")
        count += 1
        relative = item.relative_to(path).as_posix().encode("utf-8")
        file_hash, file_size = _hash_file(item)
        digest.update(relative + b"\0" + file_hash.encode("ascii") + b"\0")
        size += file_size
    return digest.hexdigest(), size, count


@dataclass(frozen=True, slots=True)
class AssociatedFileReference:
    path: str
    kind: AssociatedFileKind
    service: str = ""
    required: bool = True

    def to_mapping(self) -> JsonObject:
        return {"path": self.path, "kind": self.kind.value, "service": self.service, "required": self.required}


@dataclass(frozen=True, slots=True)
class AssociatedFileSnapshot:
    reference: AssociatedFileReference
    source_path: Path
    sha256: str
    size_bytes: int
    directory: bool

    def to_mapping(self) -> JsonObject:
        return {
            **self.reference.to_mapping(),
            "source_path": str(self.source_path),
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "directory": self.directory,
        }


@dataclass(frozen=True, slots=True)
class AssociatedFileBundle:
    files: tuple[AssociatedFileSnapshot, ...]

    def to_mapping(self) -> JsonObject:
        return {"files": [item.to_mapping() for item in self.files]}

    @staticmethod
    def _destination_name(snapshot: AssociatedFileSnapshot) -> str:
        reference = snapshot.reference
        if reference.kind is AssociatedFileKind.BUILD and reference.service:
            return f"{reference.service}-build"
        return Path(reference.path).name

    @staticmethod
    def _verify_copy(snapshot: AssociatedFileSnapshot, target: Path) -> None:
        if snapshot.directory:
            digest, size, _count = _hash_directory(target)
        else:
            digest, size = _hash_file(target)
        if digest != snapshot.sha256 or size != snapshot.size_bytes:
            raise ValidationError(
                f"El archivo asociado cambió mientras se copiaba: {snapshot.reference.path}"
            )

    def copy_public(self, destination: Path) -> None:
        public = tuple(item for item in self.files if item.reference.kind is not AssociatedFileKind.SECRET)
        planned: dict[str, AssociatedFileSnapshot] = {}
        for snapshot in public:
            name = self._destination_name(snapshot)
            previous = planned.get(name)
            if previous is not None and previous.source_path != snapshot.source_path:
                raise ValidationError(
                    f"Dos archivos asociados producirían el mismo destino: external/{name}"
                )
            planned[name] = snapshot

        destination.mkdir(parents=True, exist_ok=True)
        for name, snapshot in planned.items():
            target = destination / name
            if target.exists() or target.is_symlink():
                raise ValidationError(f"Ya existe el destino del archivo asociado: {target}")
            completed = False
            try:
                if snapshot.directory:
                    shutil.copytree(snapshot.source_path, target, symlinks=False)
                else:
                    shutil.copy2(snapshot.source_path, target, follow_symlinks=False)
                self._verify_copy(snapshot, target)
                completed = True
            finally:
                if not completed:
                    if target.is_dir() and not target.is_symlink():
                        shutil.rmtree(target, ignore_errors=True)
                    else:
                        target.unlink(missing_ok=True)


class AssociatedFileResolver:
    def __init__(self, *, maximum_total_bytes: int = 32 * 1024 * 1024, maximum_files: int = 2000) -> None:
        self.maximum_total_bytes = maximum_total_bytes
        self.maximum_files = maximum_files

    @staticmethod
    def _inside(root: Path, relative: str) -> Path:
        candidate = root / relative
        if candidate.is_symlink():
            raise ValidationError(f"El archivo asociado no puede ser un enlace simbólico: {relative}")
        resolved_root = root.resolve()
        resolved = candidate.resolve(strict=False)
        if resolved != resolved_root and resolved_root not in resolved.parents:
            raise ValidationError(f"El archivo asociado sale del directorio permitido: {relative}")
        return candidate


    def resolve(self, references: tuple[AssociatedFileReference, ...], *, root: Path) -> AssociatedFileBundle:
        snapshots: list[AssociatedFileSnapshot] = []
        total = 0
        for reference in references:
            path = self._inside(root, reference.path)
            if not path.exists():
                if reference.required:
                    raise ValidationError(f"Falta el archivo asociado obligatorio: {path}")
                continue
            if path.is_dir():
                digest, size, count = _hash_directory(path)
                if count > self.maximum_files:
                    raise ValidationError("El contexto asociado contiene demasiados archivos")
                if size > self.maximum_total_bytes:
                    raise ValidationError("Los archivos asociados superan el límite permitido")
                directory = True
            elif path.is_file():
                digest, size = _hash_file(path)
                directory = False
            else:
                raise ValidationError(f"La ruta asociada no es un archivo o directorio normal: {path}")
            total += size
            if total > self.maximum_total_bytes:
                raise ValidationError("Los archivos asociados superan el límite permitido")
            snapshots.append(AssociatedFileSnapshot(reference, path.resolve(), digest, size, directory))
        return AssociatedFileBundle(tuple(snapshots))
