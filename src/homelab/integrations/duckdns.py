from __future__ import annotations

import re
from pathlib import Path

from ..errors import CommandError, ValidationError
from .http import HttpClient

_LABEL = re.compile(r"^[A-Za-z0-9-]+$")
_TOKEN = re.compile(r"^[A-Za-z0-9._-]+$")


class DuckDnsClient:
    def __init__(self, token_file: Path, logger=None) -> None:
        self.token_file = token_file
        self.logger = logger

    def token(self) -> str:
        if not self.token_file.is_file():
            raise CommandError(f"No existe el token de DuckDNS: {self.token_file}")
        token = self.token_file.read_text(encoding="utf-8").strip()
        if not _TOKEN.fullmatch(token):
            raise ValidationError("El token de DuckDNS contiene caracteres no válidos")
        return token

    def update(self, base_domain: str, *, txt: str | None = None) -> None:
        if not base_domain.endswith(".duckdns.org"):
            raise ValidationError("El dominio base no pertenece a DuckDNS")
        label = base_domain.removesuffix(".duckdns.org")
        if not _LABEL.fullmatch(label):
            raise ValidationError("Etiqueta DuckDNS no válida")
        params = {"domains": label, "token": self.token(), "ip": ""}
        if txt is not None:
            params["txt"] = txt
        client = HttpClient(base_url="https://www.duckdns.org", timeout=30, logger=self.logger)
        try:
            response = client.request("GET", "/update", params=params, expected=(200,))
        finally:
            client.close()
        if response.text.strip() != "OK":
            raise CommandError("DuckDNS ha rechazado el dominio o el token")
