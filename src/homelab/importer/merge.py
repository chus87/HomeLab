from __future__ import annotations

import copy
import json
from collections.abc import Iterable
from typing import cast

from ..errors import ValidationError
from ..types import JsonObject, JsonValue


def _stable_key(value: JsonValue) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _merge_values(base: JsonValue, override: JsonValue) -> JsonValue:
    if isinstance(base, dict) and isinstance(override, dict):
        result = copy.deepcopy(base)
        for key, value in override.items():
            result[key] = _merge_values(result[key], value) if key in result else copy.deepcopy(value)
        return result
    if isinstance(base, list) and isinstance(override, list):
        result = copy.deepcopy(base)
        seen = {_stable_key(item) for item in result}
        for item in override:
            key = _stable_key(item)
            if key not in seen:
                result.append(copy.deepcopy(item))
                seen.add(key)
        return result
    return copy.deepcopy(override)


def merge_compose_documents(documents: Iterable[JsonObject]) -> JsonObject:
    items = list(documents)
    if not items:
        raise ValidationError("Necesito al menos un archivo Compose para combinar")
    merged: JsonValue = copy.deepcopy(items[0])
    for document in items[1:]:
        merged = _merge_values(merged, document)
    return cast(JsonObject, cast(dict[str, JsonValue], merged))
