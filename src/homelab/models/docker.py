from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..errors import CommandError


@dataclass(frozen=True, slots=True)
class DockerImageRecord:
    reference: str
    resolved: str
    image_id: str
    service: str = ""

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> "DockerImageRecord":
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
        return {
            "id": self.container_id,
            "name": self.name,
            "status": self.status,
            "health": self.health,
        }
