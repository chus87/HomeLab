from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Literal, cast

from ..types import JsonObject, ReadonlyJsonObject


PlanAction = Literal["install", "upgrade", "downgrade", "reconfigure", "start", "stop", "unchanged"]


@dataclass(frozen=True, slots=True)
class StorageChange:
    resource_id: str
    backend: Literal["local", "nas"]
    path: str
    pinned: bool

    def as_dict(self) -> JsonObject:
        return {
            "resource": self.resource_id,
            "backend": self.backend,
            "path": self.path,
            "pinned": self.pinned,
        }

    @classmethod
    def from_mapping(cls, value: ReadonlyJsonObject) -> "StorageChange":
        backend = str(value.get("backend", "local"))
        return cls(
            resource_id=str(value.get("resource", value.get("resource_id", ""))),
            backend=cast(Literal["local", "nas"], backend if backend in {"local", "nas"} else "local"),
            path=str(value.get("path", "")),
            pinned=bool(value.get("pinned", False)),
        )


@dataclass(frozen=True, slots=True)
class DomainChange:
    domain: str
    access: Literal["public", "lan", "none"]

    def as_dict(self) -> dict[str, str]:
        return {"name": self.domain, "access": self.access}

    @classmethod
    def from_mapping(cls, value: ReadonlyJsonObject) -> "DomainChange":
        access = str(value.get("access", "none"))
        return cls(
            domain=str(value.get("name", value.get("domain", ""))),
            access=cast(
                Literal["public", "lan", "none"],
                access if access in {"public", "lan", "none"} else "none",
            ),
        )


@dataclass(frozen=True, slots=True)
class PlanPreconditions:
    config_sha256: str
    lock_sha256: str
    catalog_sha256: str
    state_sha256: str

    def as_dict(self) -> dict[str, str]:
        return {
            "config_sha256": self.config_sha256,
            "lock_sha256": self.lock_sha256,
            "catalog_sha256": self.catalog_sha256,
            "state_sha256": self.state_sha256,
        }

    @classmethod
    def from_mapping(cls, value: ReadonlyJsonObject) -> "PlanPreconditions":
        return cls(
            config_sha256=str(value.get("config_sha256", "")),
            lock_sha256=str(value.get("lock_sha256", "")),
            catalog_sha256=str(value.get("catalog_sha256", "")),
            state_sha256=str(value.get("state_sha256", "")),
        )

    def changed_fields(self, other: "PlanPreconditions") -> tuple[str, ...]:
        labels = {
            "config_sha256": "configuración",
            "lock_sha256": "lock de versiones",
            "catalog_sha256": "catálogo",
            "state_sha256": "estado instalado",
        }
        return tuple(
            label
            for field_name, label in labels.items()
            if getattr(self, field_name) != getattr(other, field_name)
        )

    def compatible_for_resume(self, other: "PlanPreconditions") -> tuple[bool, tuple[str, ...]]:
        changed = tuple(
            label
            for field_name, label in (
                ("catalog_sha256", "catálogo"),
            )
            if getattr(self, field_name) != getattr(other, field_name)
        )
        return not changed, changed


@dataclass(frozen=True, slots=True)
class ApplicationPlan:
    app_id: str
    name: str
    action: PlanAction
    current_version: str | None
    target_version: str
    dependencies: tuple[str, ...]
    storage: tuple[StorageChange, ...]
    domain: DomainChange | None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    input_sha256: str = ""
    desired_checksum: str = ""

    def as_dict(self) -> JsonObject:
        return {
            "id": self.app_id,
            "name": self.name,
            "action": self.action,
            "current_version": self.current_version,
            "target_version": self.target_version,
            "dependencies": list(self.dependencies),
            "storage": [item.as_dict() for item in self.storage],
            "domain": self.domain.as_dict() if self.domain else None,
            "warnings": list(self.warnings),
            "input_sha256": self.input_sha256,
            "desired_checksum": self.desired_checksum,
        }

    @classmethod
    def from_mapping(cls, value: ReadonlyJsonObject) -> "ApplicationPlan":
        action = str(value.get("action", "unchanged"))
        if action not in {"install", "upgrade", "downgrade", "reconfigure", "start", "stop", "unchanged"}:
            action = "unchanged"
        raw_domain = value.get("domain")
        return cls(
            app_id=str(value.get("id", value.get("app_id", ""))),
            name=str(value.get("name", value.get("id", ""))),
            action=cast(PlanAction, action),
            current_version=str(value["current_version"]) if value.get("current_version") is not None else None,
            target_version=str(value.get("target_version", "")),
            dependencies=tuple(str(item) for item in value.get("dependencies", [])),
            storage=tuple(StorageChange.from_mapping(item) for item in value.get("storage", []) if isinstance(item, Mapping)),
            domain=DomainChange.from_mapping(raw_domain) if isinstance(raw_domain, Mapping) else None,
            warnings=tuple(str(item) for item in value.get("warnings", [])),
            input_sha256=str(value.get("input_sha256", "")),
            desired_checksum=str(value.get("desired_checksum", "")),
        )


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    applications: tuple[ApplicationPlan, ...]
    generated_at: str
    warnings: tuple[str, ...] = field(default_factory=tuple)
    preconditions: PlanPreconditions | None = None
    plan_id: str = ""

    def as_dict(self) -> JsonObject:
        return {
            "schema_version": 1,
            "plan_id": self.plan_id,
            "generated_at": self.generated_at,
            "warnings": list(self.warnings),
            "preconditions": self.preconditions.as_dict() if self.preconditions else None,
            "applications": [item.as_dict() for item in self.applications],
        }

    @classmethod
    def from_mapping(cls, value: ReadonlyJsonObject) -> "ExecutionPlan":
        preconditions = value.get("preconditions")
        return cls(
            applications=tuple(
                ApplicationPlan.from_mapping(item)
                for item in value.get("applications", [])
                if isinstance(item, Mapping)
            ),
            generated_at=str(value.get("generated_at", "")),
            warnings=tuple(str(item) for item in value.get("warnings", [])),
            preconditions=PlanPreconditions.from_mapping(preconditions) if isinstance(preconditions, Mapping) else None,
            plan_id=str(value.get("plan_id", "")),
        )

    def remaining(self, completed_app_ids: set[str]) -> "ExecutionPlan":
        return replace(
            self,
            applications=tuple(item for item in self.applications if item.app_id not in completed_app_ids),
        )

    def with_preconditions(self, preconditions: PlanPreconditions, *, plan_id: str | None = None) -> "ExecutionPlan":
        return replace(self, preconditions=preconditions, plan_id=plan_id if plan_id is not None else self.plan_id)
