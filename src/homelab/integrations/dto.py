from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from ..errors import CommandError
from ..types import JsonObject, JsonValue


def require_object(value: JsonValue | object, *, context: str) -> JsonObject:
    if not isinstance(value, dict):
        raise CommandError(f"{context}: se esperaba un objeto JSON")
    return cast(JsonObject, value)


def require_object_list(value: JsonValue | object, *, context: str) -> list[JsonObject]:
    if not isinstance(value, list):
        raise CommandError(f"{context}: se esperaba una lista JSON")
    result: list[JsonObject] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise CommandError(f"{context}: el elemento {index} no es un objeto JSON")
        result.append(cast(JsonObject, item))
    return result


def _optional_text(value: object) -> str | None:
    return str(value) if value not in (None, "") else None


def _positive_int(value: object, *, field: str, context: str) -> int:
    if isinstance(value, bool):
        raise CommandError(f"{context}: {field} no es un entero válido")
    try:
        result = int(cast(int | str, value))
    except (TypeError, ValueError) as exc:
        raise CommandError(f"{context}: {field} no es un entero válido") from exc
    if result <= 0:
        raise CommandError(f"{context}: {field} debe ser mayor que cero")
    return result


@dataclass(frozen=True, slots=True)
class GitHubRelease:
    tag_name: str
    name: str
    draft: bool
    prerelease: bool
    html_url: str | None = None
    published_at: str | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> GitHubRelease:
        tag = str(value.get("tag_name", ""))
        name = str(value.get("name", ""))
        if not tag and not name:
            raise CommandError("GitHub devolvió una release sin tag ni nombre")
        return cls(
            tag_name=tag,
            name=name,
            draft=bool(value.get("draft", False)),
            prerelease=bool(value.get("prerelease", False)),
            html_url=_optional_text(value.get("html_url")),
            published_at=_optional_text(value.get("published_at")),
        )

    def to_mapping(self) -> JsonObject:
        return {
            "tag_name": self.tag_name,
            "name": self.name,
            "draft": self.draft,
            "prerelease": self.prerelease,
            "html_url": self.html_url,
            "published_at": self.published_at,
        }


@dataclass(frozen=True, slots=True)
class NpmProxyHost:
    remote_id: int
    domain_names: tuple[str, ...]
    certificate_id: int | None
    payload: JsonObject

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> NpmProxyHost:
        domains = value.get("domain_names")
        if not isinstance(domains, Sequence) or isinstance(domains, (str, bytes)):
            raise CommandError("Proxy Host de NPM sin lista de dominios")
        normalized = tuple(str(domain).strip().lower() for domain in domains if str(domain).strip())
        if not normalized:
            raise CommandError("Proxy Host de NPM sin dominio")
        certificate = value.get("certificate_id")
        certificate_id = int(certificate) if isinstance(certificate, int) and not isinstance(certificate, bool) else None
        return cls(
            remote_id=_positive_int(value.get("id"), field="id", context="Proxy Host de NPM"),
            domain_names=normalized,
            certificate_id=certificate_id,
            payload=cast(JsonObject, dict(value)),
        )

    def to_mapping(self) -> JsonObject:
        return dict(self.payload)


@dataclass(frozen=True, slots=True)
class NpmCertificate:
    certificate_id: int
    domain_names: tuple[str, ...]
    provider: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> NpmCertificate:
        domains = value.get("domain_names", [])
        if not isinstance(domains, Sequence) or isinstance(domains, (str, bytes)):
            raise CommandError("Certificado de NPM con dominios inválidos")
        return cls(
            certificate_id=_positive_int(value.get("id"), field="id", context="Certificado de NPM"),
            domain_names=tuple(str(domain) for domain in domains),
            provider=str(value.get("provider", "")),
        )


@dataclass(frozen=True, slots=True)
class NpmDnsProvider:
    provider_id: str
    name: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> NpmDnsProvider:
        provider_id = str(value.get("id", ""))
        name = str(value.get("name", ""))
        if not provider_id and not name:
            raise CommandError("Proveedor DNS de NPM sin identificador")
        return cls(provider_id=provider_id, name=name)


@dataclass(frozen=True, slots=True)
class DockerImageRecord:
    reference: str
    resolved: str
    image_id: str
    service: str = ""

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> DockerImageRecord:
        reference = str(value.get("reference", ""))
        if not reference:
            raise CommandError("Registro de imagen Docker sin referencia")
        return cls(
            reference=reference,
            resolved=str(value.get("resolved", reference)),
            image_id=str(value.get("image_id", "")),
            service=str(value.get("service", "")),
        )

    def to_mapping(self) -> dict[str, str]:
        return {
            "reference": self.reference,
            "resolved": self.resolved,
            "image_id": self.image_id,
            **({"service": self.service} if self.service else {}),
        }


@dataclass(frozen=True, slots=True)
class DockerContainerState:
    container_id: str
    name: str
    status: str
    health: str

    def to_mapping(self) -> dict[str, str]:
        return {"id": self.container_id, "name": self.name, "status": self.status, "health": self.health}
