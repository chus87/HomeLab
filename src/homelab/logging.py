from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_SECRET_PATTERNS = (
    re.compile(r"(?i)(token|password|secret|authorization)(\s*[=:]\s*)([^\s,;]+)"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+\-/]+=*"),
)


def redact(value: str) -> str:
    result = value
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 3:
            result = pattern.sub(r"\1\2<redacted>", result)
        else:
            result = pattern.sub(r"\1<redacted>", result)
    return result


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "timestamp": datetime.now().astimezone().isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        for key in ("operation_id", "app", "step", "error_type"):
            value = getattr(record, key, None)
            if value:
                data[key] = value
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
        stream.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(stream)
    return logger
