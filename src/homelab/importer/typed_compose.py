from __future__ import annotations

import copy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import cast

from ..errors import ValidationError
from ..types import JsonObject, JsonValue


class EnvironmentFileScope(StrEnum):
    PROJECT = "project"
    SERVICE = "service"


class EnvironmentFileFormat(StrEnum):
    COMPOSE = "compose"
    RAW = "raw"


@dataclass(frozen=True, slots=True)
class EnvironmentFileReference:
    path: str
    scope: EnvironmentFileScope
    services: tuple[str, ...] = ()
    required: bool = True
    format: EnvironmentFileFormat = EnvironmentFileFormat.COMPOSE

    @classmethod
    def from_raw(cls, value: object, *, service: str) -> "EnvironmentFileReference":
        if isinstance(value, str):
            return cls(value, EnvironmentFileScope.SERVICE, (service,))
        if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
            raise ValidationError(f"{service}.env_file contiene una entrada no válida")
        path = value.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValidationError(f"{service}.env_file necesita una ruta")
        required = value.get("required", True)
        if not isinstance(required, bool):
            raise ValidationError(f"{service}.env_file.required debe ser booleano")
        raw_format = value.get("format", "compose")
        try:
            file_format = EnvironmentFileFormat(str(raw_format))
        except ValueError as exc:
            raise ValidationError(f"{service}.env_file.format no es válido: {raw_format}") from exc
        return cls(path.strip(), EnvironmentFileScope.SERVICE, (service,), required, file_format)

    def to_mapping(self) -> JsonObject:
        return {
            "path": self.path,
            "scope": self.scope.value,
            "services": list(self.services),
            "required": self.required,
            "format": self.format.value,
        }


@dataclass(frozen=True, slots=True)
class ComposeServiceSpec:
    name: str
    image: str
    profiles: tuple[str, ...]
    environment_files: tuple[EnvironmentFileReference, ...]
    raw: JsonObject = field(repr=False)

    @classmethod
    def from_mapping(cls, name: str, value: object) -> "ComposeServiceSpec":
        if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
            raise ValidationError(f"services.{name} debe ser un objeto")
        raw = cast(JsonObject, copy.deepcopy(cast(dict[str, JsonValue], value)))
        image = raw.get("image", "")
        if image is not None and not isinstance(image, str):
            raise ValidationError(f"services.{name}.image debe ser texto")
        raw_profiles = raw.get("profiles", [])
        if isinstance(raw_profiles, str):
            profiles = (raw_profiles,)
        elif isinstance(raw_profiles, list) and all(isinstance(item, str) for item in raw_profiles):
            profiles = tuple(cast(list[str], raw_profiles))
        elif raw_profiles in (None, []):
            profiles = ()
        else:
            raise ValidationError(f"services.{name}.profiles debe ser una lista de texto")
        raw_env_files = raw.get("env_file", [])
        if isinstance(raw_env_files, (str, dict)):
            env_values = [raw_env_files]
        elif isinstance(raw_env_files, list):
            env_values = raw_env_files
        elif raw_env_files is None:
            env_values = []
        else:
            raise ValidationError(f"services.{name}.env_file debe ser texto, objeto o lista")
        env_files = tuple(EnvironmentFileReference.from_raw(item, service=name) for item in env_values)
        return cls(name=name, image=str(image or ""), profiles=profiles, environment_files=env_files, raw=raw)

    def to_mapping(self) -> JsonObject:
        return copy.deepcopy(self.raw)


@dataclass(frozen=True, slots=True)
class ComposeProjectSpec:
    name: str
    services: tuple[ComposeServiceSpec, ...]
    raw: JsonObject = field(repr=False)
    sources: tuple[str, ...] = ()
    active_profiles: frozenset[str] = frozenset()

    @classmethod
    def from_mapping(
        cls,
        value: JsonObject,
        *,
        sources: tuple[str, ...] = (),
        active_profiles: frozenset[str] = frozenset(),
    ) -> "ComposeProjectSpec":
        services_raw = value.get("services")
        if not isinstance(services_raw, dict) or not services_raw:
            raise ValidationError("El Compose no contiene ningún servicio")
        if not all(isinstance(key, str) for key in services_raw):
            raise ValidationError("Todos los nombres de servicio deben ser texto")
        all_services = tuple(
            ComposeServiceSpec.from_mapping(name, item)
            for name, item in cast(dict[str, object], services_raw).items()
        )
        selected = tuple(
            service
            for service in all_services
            if not service.profiles or bool(active_profiles.intersection(service.profiles))
        )
        if not selected:
            raise ValidationError("Los perfiles seleccionados no dejan ningún servicio activo")
        raw = cast(JsonObject, copy.deepcopy(value))
        raw["services"] = {service.name: service.to_mapping() for service in selected}
        return cls(
            name=str(value.get("name", "")),
            services=selected,
            raw=raw,
            sources=sources,
            active_profiles=active_profiles,
        )

    @property
    def environment_files(self) -> tuple[EnvironmentFileReference, ...]:
        deduplicated: dict[tuple[str, EnvironmentFileScope, tuple[str, ...]], EnvironmentFileReference] = {}
        for service in self.services:
            for reference in service.environment_files:
                key = (reference.path, reference.scope, reference.services)
                deduplicated[key] = reference
        return tuple(deduplicated.values())

    def service(self, name: str) -> ComposeServiceSpec:
        for service in self.services:
            if service.name == name:
                return service
        raise ValidationError(f"El servicio {name} no existe en el Compose activo")

    def to_mapping(self) -> JsonObject:
        return copy.deepcopy(self.raw)
