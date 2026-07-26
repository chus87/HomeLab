from __future__ import annotations

import os
import secrets
from pathlib import Path

from ..atomic import atomic_write_text
from ..dotenv import parse_dotenv
from ..errors import ConfigurationError
from ..locks import file_lock


class SecretStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)

    def path(self, app_id: str) -> Path:
        return self.root / f"{app_id}.env"

    def read(self, app_id: str) -> dict[str, str]:
        path = self.path(app_id)
        if path.is_symlink():
            raise ConfigurationError(f"Secreto enlazado simbólicamente: {path}")
        return parse_dotenv(path)

    def get(self, app_id: str, key: str, length: int = 36) -> str:
        path = self.path(app_id)
        lock = path.with_suffix(path.suffix + ".lock")
        with file_lock(lock):
            values = self.read(app_id)
            value = values.get(key)
            if value:
                return value
            value = secrets.token_urlsafe(max(length, 24))[:length]
            values[key] = value
            self._write(path, values)
            return value

    def set(self, app_id: str, key: str, value: str) -> None:
        path = self.path(app_id)
        lock = path.with_suffix(path.suffix + ".lock")
        with file_lock(lock):
            values = self.read(app_id)
            values[key] = value
            self._write(path, values)

    @staticmethod
    def _write(path: Path, values: dict[str, str]) -> None:
        lines: list[str] = []
        for key, value in sorted(values.items()):
            if "\n" in value:
                raise ConfigurationError(f"El secreto {key} contiene saltos de línea")
            lines.append(f"{key}={value}")
        atomic_write_text(path, "\n".join(lines) + "\n", mode=0o600)
