from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import cast

import yaml

from ..errors import ValidationError
from ..types import JsonObject, JsonValue

_ANCHOR_RE = re.compile(rb"(?m)(?:^|[\s,{\[])&[A-Za-z0-9_-]+")
_ALIAS_RE = re.compile(rb"(?m)(?:^|[\s,{\[])\*[A-Za-z0-9_-]+")


def _validate_tree(value: object, *, depth: int = 0, counter: list[int] | None = None) -> None:
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] > 20_000:
        raise ValidationError("El YAML contiene demasiados elementos")
    if depth > 40:
        raise ValidationError("El YAML contiene una estructura demasiado profunda")
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValidationError("Todas las claves del Compose deben ser texto")
            _validate_tree(item, depth=depth + 1, counter=counter)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for item in value:
            _validate_tree(item, depth=depth + 1, counter=counter)
    elif value is not None and not isinstance(value, (str, int, float, bool)):
        raise ValidationError("El YAML contiene un tipo de dato no admitido")


def parse_compose(content: bytes) -> JsonObject:
    if content.count(b"\x00"):
        raise ValidationError("El Compose contiene bytes nulos")
    if len(_ANCHOR_RE.findall(content)) + len(_ALIAS_RE.findall(content)) > 100:
        raise ValidationError("El YAML utiliza demasiadas anclas o alias")
    try:
        documents = list(yaml.safe_load_all(content.decode("utf-8")))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ValidationError(f"El Compose no contiene YAML UTF-8 válido: {exc}") from exc
    if len(documents) != 1:
        raise ValidationError("El archivo debe contener un único documento YAML")
    loaded = documents[0]
    if not isinstance(loaded, dict) or not all(isinstance(key, str) for key in loaded):
        raise ValidationError("El Compose debe contener un objeto en la raíz")
    _validate_tree(loaded)
    services = loaded.get("services")
    if not isinstance(services, dict) or not services:
        raise ValidationError("El Compose no contiene ningún servicio")
    return cast(JsonObject, cast(dict[str, JsonValue], loaded))
