from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Protocol

from .errors import HomelabError


def to_primitive(value: object) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        return {key: to_primitive(item) for key, item in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): to_primitive(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_primitive(item) for item in value]
    return value


class Presenter(Protocol):
    def success(self, data: object, *, warnings: list[str], meta: dict[str, object]) -> str: ...

    def failure(self, error: HomelabError, *, meta: dict[str, object]) -> str: ...

    def event(self, event: str, data: object) -> str: ...


class HumanPresenter:
    def success(self, data: object, *, warnings: list[str], meta: dict[str, object]) -> str:
        del warnings, meta
        return str(data) if data is not None else ""

    def failure(self, error: HomelabError, *, meta: dict[str, object]) -> str:
        del meta
        return str(error)

    def event(self, event: str, data: object) -> str:
        return f"{event}: {data}"


class JsonPresenter:
    def success(self, data: object, *, warnings: list[str], meta: dict[str, object]) -> str:
        envelope = {
            "ok": True,
            "data": to_primitive(data),
            "warnings": warnings,
            "meta": to_primitive(meta),
        }
        return json.dumps(envelope, ensure_ascii=False, indent=2, sort_keys=True)

    def failure(self, error: HomelabError, *, meta: dict[str, object]) -> str:
        envelope = {
            "ok": False,
            "error": error.to_mapping(),
            "warnings": [],
            "meta": to_primitive(meta),
        }
        return json.dumps(envelope, ensure_ascii=False, indent=2, sort_keys=True)

    def event(self, event: str, data: object) -> str:
        return json.dumps(
            {"event": event, "data": to_primitive(data)},
            ensure_ascii=False,
            sort_keys=True,
        )


class JsonLinesPresenter(JsonPresenter):
    def success(self, data: object, *, warnings: list[str], meta: dict[str, object]) -> str:
        return self.event(
            "result",
            {"ok": True, "data": data, "warnings": warnings, "meta": meta},
        )

    def failure(self, error: HomelabError, *, meta: dict[str, object]) -> str:
        return self.event(
            "error",
            {"ok": False, "error": error.to_mapping(), "warnings": [], "meta": meta},
        )
