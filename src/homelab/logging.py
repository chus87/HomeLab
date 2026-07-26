from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Protocol

from .types import JsonObject

class LoggerPort(Protocol):
    def debug(self, message: str, *args: object) -> None: ...
    def info(self, message: str, *args: object) -> None: ...
    def warning(self, message: str, *args: object) -> None: ...
    def error(self, message: str, *args: object) -> None: ...
    def exception(self, message: str, *args: object) -> None: ...


_SECRET_KEY = r"(?:access[_-]?token|refresh[_-]?token|api[_-]?key|token|password|passwd|secret|authorization)"
_SECRET_PATTERNS = (
    # Cabeceras completas: evita dejar el token después del esquema Bearer/Basic.
    re.compile(r"(?i)(\bAuthorization\s*[:=]\s*)(?:Bearer|Basic)\s+[^\s,;]+"),
    # JSON, dotenv, cabeceras y pares clave=valor. Conserva el separador y oculta únicamente el valor.
    re.compile(
        r"(?i)([\"']?" + _SECRET_KEY + r"[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;&}]+)"
    ),
    # Secretos incluidos en query strings.
    re.compile(rf"(?i)([?&]{_SECRET_KEY}=)([^&#\s]+)"),
    # Cabeceras Authorization habituales.
    re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+\-/]+=*"),
    re.compile(r"(?i)(\bBasic\s+)[A-Za-z0-9+/]+=*"),
)


def redact(value: str) -> str:
    """Oculta secretos reconocibles sin modificar el resto del diagnóstico."""
    result = str(value)
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub(r"\1<redacted>", result)
    return result


class RedactingFormatter(logging.Formatter):
    """Formatter de texto que aplica redacción al mensaje y a la excepción final."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: JsonObject = {
            "timestamp": datetime.now().astimezone().isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        for key in ("operation_id", "app", "step", "error_type"):
            value = getattr(record, key, None)
            if value:
                data[key] = redact(str(value))
        if record.exc_info:
            data["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(data, ensure_ascii=False, sort_keys=True)


class SecureRotatingFileHandler(RotatingFileHandler):
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        super().__init__(path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        self.path = path
        os.chmod(path, 0o600)

    def doRollover(self) -> None:  # noqa: N802 - API de logging.
        super().doRollover()
        if self.path.exists():
            os.chmod(self.path, 0o600)
        for index in range(1, self.backupCount + 1):
            rotated = Path(f"{self.path}.{index}")
            if rotated.exists():
                os.chmod(rotated, 0o600)


def configure_logging(log_dir: Path, *, verbose: bool = False, json_only: bool = False) -> logging.Logger:
    logger = logging.getLogger("homelab")
    for handler in logger.handlers:
        handler.close()
    logger.handlers.clear()
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    file_handler = SecureRotatingFileHandler(log_dir / "homelab.jsonl")
    file_handler.setFormatter(JsonLineFormatter())
    logger.addHandler(file_handler)
    if not json_only:
        stream = logging.StreamHandler(sys.stderr)
        stream.setLevel(logging.DEBUG if verbose else logging.INFO)
        stream.setFormatter(RedactingFormatter("%(message)s"))
        logger.addHandler(stream)
    return logger
