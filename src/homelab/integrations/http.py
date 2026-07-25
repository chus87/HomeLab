from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import cast

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None

from ..errors import CommandError
from ..logging import redact
from ..types import JsonObject, JsonValue
from .dto import require_object, require_object_list


class HttpClient:
    def __init__(self, *, base_url: str = "", timeout: float = 30.0, logger: object | None = None) -> None:
        if httpx is None:
            raise CommandError("Falta la dependencia Python httpx")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.logger = logger
        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 10.0)),
            follow_redirects=True,
            headers={"User-Agent": "Homelab-Installer/4"},
            verify=True,
        )

    def close(self) -> None:
        self.client.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        json_data: JsonValue = None,
        data: Mapping[str, str] | str | bytes | None = None,
        params: Mapping[str, str] | None = None,
        retries: int = 2,
        expected: tuple[int, ...] = (200,),
    ) -> "httpx.Response":
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                response = self.client.request(
                    method,
                    path,
                    headers=headers,
                    json=json_data,
                    data=data,
                    params=params,
                )
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < retries:
                    time.sleep(min(2**attempt, 5))
                    continue
                raise CommandError(
                    redact(f"Error HTTP en {self.base_url}{path}: {exc}"),
                    retryable=True,
                ) from exc
            if response.status_code in expected:
                return response
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < retries:
                    delay = response.headers.get("Retry-After")
                    time.sleep(float(delay) if delay and delay.isdigit() else min(2**attempt, 5))
                    continue
            detail = redact(response.text[:1000])
            location = redact(f"{self.base_url}{path}")
            raise CommandError(f"HTTP {response.status_code} en {location}: {detail}")
        raise CommandError(f"Error HTTP: {last_error}")

    def get_json(self, path: str, **kwargs: object) -> JsonValue:
        response = self.request("GET", path, **kwargs)
        try:
            return cast(JsonValue, response.json())
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            raise CommandError(redact(f"Respuesta JSON inválida de {self.base_url}{path}")) from exc

    def get_json_object(self, path: str, **kwargs: object) -> JsonObject:
        return require_object(self.get_json(path, **kwargs), context=f"Respuesta de {self.base_url}{path}")

    def get_json_objects(self, path: str, **kwargs: object) -> list[JsonObject]:
        return require_object_list(self.get_json(path, **kwargs), context=f"Respuesta de {self.base_url}{path}")
