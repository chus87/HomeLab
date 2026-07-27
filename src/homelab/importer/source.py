from __future__ import annotations

import hashlib
import ipaddress
import socket
from collections.abc import Callable, Iterable
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from ..errors import ValidationError
from .models import SourceDocument

Resolver = Callable[[str], Iterable[str]]
Requester = Callable[[str], httpx.Response]

_ALLOWED_CONTENT_TYPES = {
    "application/x-yaml",
    "application/yaml",
    "text/yaml",
    "text/x-yaml",
    "text/plain",
    "application/octet-stream",
    "",
}


def _system_resolver(host: str) -> tuple[str, ...]:
    try:
        records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValidationError(f"No se ha podido resolver el servidor {host}") from exc
    return tuple(sorted({str(item[4][0]) for item in records}))


def _is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


class ComposeSourceLoader:
    def __init__(
        self,
        *,
        resolver: Resolver = _system_resolver,
        requester: Requester | None = None,
    ) -> None:
        self.resolver = resolver
        self.requester = requester

    @staticmethod
    def _request(url: str, maximum_bytes: int) -> httpx.Response:
        with httpx.Client(
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=False,
            headers={"User-Agent": "Homelab-Installer/5 compose-importer"},
            verify=True,
        ) as client:
            with client.stream("GET", url) as streamed:
                if streamed.status_code in {301, 302, 303, 307, 308} or streamed.status_code != 200:
                    return httpx.Response(
                        streamed.status_code,
                        headers=streamed.headers,
                        request=streamed.request,
                    )
                raw_length = streamed.headers.get("content-length", "")
                if raw_length.isdigit() and int(raw_length) > maximum_bytes:
                    raise ValidationError(f"El archivo descargado supera el límite de {maximum_bytes} bytes")
                chunks: list[bytes] = []
                total = 0
                for chunk in streamed.iter_bytes():
                    total += len(chunk)
                    if total > maximum_bytes:
                        raise ValidationError(f"El archivo descargado supera el límite de {maximum_bytes} bytes")
                    chunks.append(chunk)
                return httpx.Response(
                    streamed.status_code,
                    content=b"".join(chunks),
                    headers=streamed.headers,
                    request=streamed.request,
                )

    @staticmethod
    def _read_local(path: Path, maximum_bytes: int) -> bytes:
        if path.is_symlink() or not path.is_file():
            raise ValidationError(f"El archivo Compose no está disponible o es un enlace simbólico: {path}")
        size = path.stat().st_size
        if size > maximum_bytes:
            raise ValidationError(f"El archivo Compose ocupa {size} bytes; el límite es {maximum_bytes}")
        content = path.read_bytes()
        if not content:
            raise ValidationError("El archivo Compose está vacío")
        return content

    def _validate_url(self, url: str, *, allow_http: bool) -> None:
        parsed = urlsplit(url)
        allowed_schemes = {"https", "http"} if allow_http else {"https"}
        if parsed.scheme not in allowed_schemes:
            raise ValidationError("Por seguridad, la URL debe usar HTTPS")
        if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValidationError("La URL contiene credenciales, fragmentos o un servidor no válido")
        default_port = 443 if parsed.scheme == "https" else 80
        if parsed.port not in {None, default_port}:
            raise ValidationError("La URL utiliza un puerto no permitido")
        addresses = tuple(self.resolver(parsed.hostname))
        if not addresses or not all(_is_public(address) for address in addresses):
            raise ValidationError("La URL apunta a una red privada, local o reservada")

    def load(self, source: str, *, allow_http: bool = False, maximum_bytes: int = 2 * 1024 * 1024) -> SourceDocument:
        if maximum_bytes < 1024:
            raise ValidationError("El límite de descarga debe ser de al menos 1024 bytes")
        path = Path(source).expanduser()
        if path.exists() or source.startswith(('.', '/')):
            content = self._read_local(path, maximum_bytes)
            return SourceDocument(
                source=source,
                final_source=str(path.resolve()),
                content=content,
                sha256=hashlib.sha256(content).hexdigest(),
                local_path=path.resolve(),
            )

        current = source
        for _redirect in range(4):
            self._validate_url(current, allow_http=allow_http)
            try:
                response = self.requester(current) if self.requester is not None else self._request(current, maximum_bytes)
            except httpx.HTTPError as exc:
                raise ValidationError(f"No se ha podido descargar el Compose: {exc}") from exc
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location", "")
                if not location:
                    raise ValidationError("La descarga redirige, pero no indica el destino")
                current = urljoin(current, location)
                continue
            if response.status_code != 200:
                raise ValidationError(f"La descarga ha respondido con HTTP {response.status_code}")
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if content_type not in _ALLOWED_CONTENT_TYPES:
                raise ValidationError(f"El servidor ha devuelto un tipo de contenido inesperado: {content_type}")
            content = response.content
            if not content:
                raise ValidationError("El archivo descargado está vacío")
            if len(content) > maximum_bytes:
                raise ValidationError(f"El archivo descargado supera el límite de {maximum_bytes} bytes")
            return SourceDocument(
                source=source,
                final_source=current,
                content=content,
                sha256=hashlib.sha256(content).hexdigest(),
            )
        raise ValidationError("La descarga contiene demasiadas redirecciones")
