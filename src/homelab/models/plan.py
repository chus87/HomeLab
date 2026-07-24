from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


PlanAction = Literal["install", "upgrade", "downgrade", "reconfigure", "start", "stop", "unchanged"]


@dataclass(frozen=True, slots=True)
class StorageChange:
    resource_id: str
    backend: Literal["local", "nas"]
    path: str
    pinned: bool


@dataclass(frozen=True, slots=True)
class DomainChange:
    domain: str
    access: Literal["public", "lan", "none"]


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


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    applications: tuple[ApplicationPlan, ...]
    generated_at: str
    warnings: tuple[str, ...] = field(default_factory=tuple)
