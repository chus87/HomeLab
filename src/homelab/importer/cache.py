from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from ..atomic import atomic_write_bytes, atomic_write_json
from ..errors import ValidationError
from ..types import JsonObject
from .models import SourceDocument


@dataclass(frozen=True, slots=True)
class CacheStats:
    hits: int = 0
    misses: int = 0
    writes: int = 0


class ImportCache:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._hits = 0
        self._misses = 0
        self._writes = 0

    @property
    def stats(self) -> CacheStats:
        return CacheStats(self._hits, self._misses, self._writes)

    def _content_path(self, digest: str) -> Path:
        return self.root / "sha256" / digest[:2] / digest

    def _index_path(self) -> Path:
        return self.root / "sources.json"

    def put(self, document: SourceDocument) -> None:
        path = self._content_path(document.sha256)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            atomic_write_bytes(path, document.content, mode=0o600)
            self._writes += 1
        index = self._read_index()
        index[document.source] = {"sha256": document.sha256, "final_source": document.final_source}
        atomic_write_json(self._index_path(), index, mode=0o600)

    def get(self, source: str) -> SourceDocument | None:
        index = self._read_index()
        metadata = index.get(source)
        if not isinstance(metadata, dict):
            self._misses += 1
            return None
        digest = metadata.get("sha256")
        final_source = metadata.get("final_source")
        if not isinstance(digest, str) or not isinstance(final_source, str):
            self._misses += 1
            return None
        path = self._content_path(digest)
        if not path.is_file() or path.is_symlink():
            self._misses += 1
            return None
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValidationError("La caché de importación contiene un archivo alterado")
        self._hits += 1
        return SourceDocument(source, final_source, content, digest)

    def _read_index(self) -> JsonObject:
        path = self._index_path()
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError("El índice de la caché de importación está dañado") from exc
        if not isinstance(raw, dict):
            raise ValidationError("El índice de la caché debe contener un objeto")
        return raw
