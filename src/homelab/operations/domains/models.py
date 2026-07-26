from __future__ import annotations

import re
from dataclasses import dataclass

from ...errors import ValidationError
from ...types import JsonObject

_DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


@dataclass(frozen=True, slots=True)
class ProxyMutation:
    action: str
    app_id: str
    remote_id: int
    previous: JsonObject | None = None


def validate_domain(domain: str) -> str:
    value = domain.strip().lower()
    invalid = len(value) > 253 or any(mark in value for mark in ("/", ":", " "))
    if invalid or not _DOMAIN_RE.fullmatch(value):
        raise ValidationError(f"Dominio no válido: {domain}")
    return value
