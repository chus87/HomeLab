from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from ..atomic import atomic_write_json
from ..errors import ValidationError
from ..types import JsonObject


class ImportState(StrEnum):
    ACQUIRED = "acquired"
    PARSED = "parsed"
    ANALYSED = "analysed"
    WAITING_FOR_FILES = "waiting_for_files"
    WAITING_FOR_DECISIONS = "waiting_for_decisions"
    READY = "ready"
    GENERATED = "generated"
    VALIDATED = "validated"
    TESTED = "tested"
    ACTIVE = "active"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ImportSession:
    session_id: str
    state: ImportState
    source: str
    source_sha256: str
    app_id: str = ""
    pending_files: tuple[str, ...] = ()
    pending_decisions: tuple[str, ...] = ()
    updated_at: str = ""

    def to_mapping(self) -> JsonObject:
        return {
            "session_id": self.session_id,
            "state": self.state.value,
            "source": self.source,
            "source_sha256": self.source_sha256,
            "app_id": self.app_id,
            "pending_files": list(self.pending_files),
            "pending_decisions": list(self.pending_decisions),
            "updated_at": self.updated_at or datetime.now(UTC).isoformat(),
        }

    @classmethod
    def from_mapping(cls, value: JsonObject) -> "ImportSession":
        try:
            return cls(
                session_id=str(value["session_id"]),
                state=ImportState(str(value["state"])),
                source=str(value["source"]),
                source_sha256=str(value["source_sha256"]),
                app_id=str(value.get("app_id", "")),
                pending_files=tuple(str(item) for item in value.get("pending_files", [])),
                pending_decisions=tuple(str(item) for item in value.get("pending_decisions", [])),
                updated_at=str(value.get("updated_at", "")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError("La sesión de importación está dañada") from exc


class ImportSessionStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, session_id: str) -> Path:
        if not session_id or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-" for char in session_id):
            raise ValidationError("El identificador de sesión no es válido")
        return self.root / f"{session_id}.json"

    def save(self, session: ImportSession) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path(session.session_id), session.to_mapping(), mode=0o600)

    def load(self, session_id: str) -> ImportSession:
        path = self.path(session_id)
        if not path.is_file() or path.is_symlink():
            raise ValidationError(f"No existe la sesión de importación {session_id}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError("No se ha podido leer la sesión de importación") from exc
        if not isinstance(raw, dict):
            raise ValidationError("La sesión de importación no contiene un objeto")
        return ImportSession.from_mapping(raw)
