from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Literal

from ..types import JsonObject
from .associated_files import AssociatedFileBundle, AssociatedFileReference
from .diffing import ImportChange
from .env_files import EnvironmentBundle
from .rules import DecisionAction, RiskDecision
from .typed_compose import ComposeProjectSpec, EnvironmentFileReference


class RiskLevel(StrEnum):
    INFO = "info"
    WARNING = "warning"
    BLOCKER = "blocker"


class StoragePreference(StrEnum):
    LOCAL = "local"
    NAS = "nas"


class AccessMode(StrEnum):
    NONE = "none"
    LAN = "lan"
    PUBLIC = "public"


@dataclass(frozen=True, slots=True)
class SourceDocument:
    source: str
    final_source: str
    content: bytes
    sha256: str
    local_path: Path | None = None


@dataclass(frozen=True, slots=True)
class ImportFinding:
    code: str
    level: RiskLevel
    title: str
    explanation: str
    service: str = ""
    field: str = ""
    requires_confirmation: bool = False
    allowed_actions: tuple[DecisionAction, ...] = ()
    recommended_action: DecisionAction | None = None
    fingerprint: str = ""

    def key(self) -> str:
        return f"{self.code}:{self.service}:{self.field}"

    def to_mapping(self) -> JsonObject:
        return {
            "code": self.code,
            "level": self.level.value,
            "title": self.title,
            "explanation": self.explanation,
            "service": self.service,
            "field": self.field,
            "requires_confirmation": self.requires_confirmation,
            "allowed_actions": [item.value for item in self.allowed_actions],
            "recommended_action": self.recommended_action.value if self.recommended_action else None,
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True, slots=True)
class ComposeVariable:
    name: str
    default: str
    required: bool
    secret: bool
    suggested: str = ""

    def to_mapping(self) -> JsonObject:
        return {
            "name": self.name,
            "default": self.default,
            "required": self.required,
            "secret": self.secret,
            "suggested": self.suggested,
        }


@dataclass(frozen=True, slots=True)
class StorageCandidate:
    resource_id: str
    service: str
    source: str
    target: str
    read_only: bool
    resource_class: str
    recommended: StoragePreference
    network_allowed: bool
    env_name: str

    def to_mapping(self) -> JsonObject:
        return {
            "resource_id": self.resource_id,
            "service": self.service,
            "source": self.source,
            "target": self.target,
            "read_only": self.read_only,
            "resource_class": self.resource_class,
            "recommended": self.recommended.value,
            "network_allowed": self.network_allowed,
            "env_name": self.env_name,
        }


@dataclass(frozen=True, slots=True)
class PortCandidate:
    service: str
    container_port: int
    published_port: int | None
    protocol: Literal["tcp", "udp"]

    def key(self) -> str:
        return f"{self.service}:{self.container_port}/{self.protocol}"

    def to_mapping(self) -> JsonObject:
        return {
            "service": self.service,
            "container_port": self.container_port,
            "published_port": self.published_port,
            "protocol": self.protocol,
        }


@dataclass(frozen=True, slots=True)
class ServiceSummary:
    name: str
    image: str
    role: str
    ports: tuple[PortCandidate, ...]
    has_healthcheck: bool

    def to_mapping(self) -> JsonObject:
        return {
            "name": self.name,
            "image": self.image,
            "role": self.role,
            "ports": [item.to_mapping() for item in self.ports],
            "has_healthcheck": self.has_healthcheck,
        }


@dataclass(frozen=True, slots=True)
class ComposeAnalysis:
    source: SourceDocument
    project_name: str
    services: tuple[ServiceSummary, ...]
    storage: tuple[StorageCandidate, ...]
    ports: tuple[PortCandidate, ...]
    variables: tuple[ComposeVariable, ...]
    findings: tuple[ImportFinding, ...]
    compose: ComposeProjectSpec = field(repr=False)
    environment_files: tuple[EnvironmentFileReference, ...] = ()
    associated_files: tuple[AssociatedFileReference, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.compose, dict):
            raw = dict(self.compose)
            if not raw.get("services") and self.services:
                raw["services"] = {item.name: {"image": item.image} for item in self.services}
            object.__setattr__(self, "compose", ComposeProjectSpec.from_mapping(raw))

    @property
    def blockers(self) -> tuple[ImportFinding, ...]:
        return tuple(item for item in self.findings if item.level is RiskLevel.BLOCKER)

    @property
    def confirmations(self) -> tuple[ImportFinding, ...]:
        return tuple(item for item in self.findings if item.requires_confirmation)

    @property
    def proxy_candidates(self) -> tuple[PortCandidate, ...]:
        return tuple(item for item in self.ports if item.protocol == "tcp")

    def to_mapping(self) -> JsonObject:
        return {
            "source": self.source.final_source,
            "source_sha256": self.source.sha256,
            "project_name": self.project_name,
            "sources": list(self.compose.sources),
            "profiles": sorted(self.compose.active_profiles),
            "services": [item.to_mapping() for item in self.services],
            "storage": [item.to_mapping() for item in self.storage],
            "ports": [item.to_mapping() for item in self.ports],
            "variables": [item.to_mapping() for item in self.variables],
            "environment_files": [item.to_mapping() for item in self.environment_files],
            "associated_files": [item.to_mapping() for item in self.associated_files],
            "findings": [item.to_mapping() for item in self.findings],
            "blockers": len(self.blockers),
        }


@dataclass(frozen=True, slots=True)
class ImportAnswers:
    app_id: str
    name: str
    description: str
    category: str
    homepage: str
    access: AccessMode
    proxy_service: str
    proxy_port: int
    storage: dict[str, StoragePreference]
    variables: dict[str, str]
    image_tags: dict[str, str]
    accepted_risks: frozenset[str]
    keep_ports: frozenset[str]
    activate: bool
    risk_decisions: tuple[RiskDecision, ...] = ()
    environment_root: Path | None = None
    environment: EnvironmentBundle | None = None
    associated: AssociatedFileBundle | None = None


@dataclass(frozen=True, slots=True)
class ImportRequest:
    source: str
    app_id: str = ""
    name: str = ""
    description: str = ""
    category: str = "other"
    homepage: str = ""
    access: AccessMode | None = None
    proxy_service: str = ""
    proxy_port: int = 0
    storage: dict[str, StoragePreference] = field(default_factory=dict)
    variables: dict[str, str] = field(default_factory=dict)
    image_tags: dict[str, str] = field(default_factory=dict)
    accepted_risks: frozenset[str] = frozenset()
    keep_ports: frozenset[str] = frozenset()
    activate: bool = False
    allow_http: bool = False
    maximum_bytes: int = 2 * 1024 * 1024
    overrides: tuple[str, ...] = ()
    profiles: frozenset[str] = frozenset()
    files_dir: Path | None = None
    risk_actions: dict[str, DecisionAction] = field(default_factory=dict)
    risk_reasons: dict[str, str] = field(default_factory=dict)
    session_id: str = ""
    resume: bool = False
    refresh: bool = False
    use_cache: bool = True


@dataclass(frozen=True, slots=True)
class ImportResult:
    analysis: ComposeAnalysis
    module_path: Path | None
    status: Literal["analysed", "generated", "waiting_for_files", "waiting_for_decisions"]
    report_path: Path | None
    session_id: str = ""
    state: str = ""

    def to_mapping(self) -> JsonObject:
        return {
            "status": self.status,
            "module_path": str(self.module_path) if self.module_path else None,
            "report_path": str(self.report_path) if self.report_path else None,
            "session_id": self.session_id,
            "state": self.state,
            "analysis": self.analysis.to_mapping(),
        }


@dataclass(frozen=True, slots=True)
class RefreshComposeResult:
    analysis: ComposeAnalysis
    changes: tuple[ImportChange, ...]
    draft_path: Path | None
    session_id: str

    def to_mapping(self) -> JsonObject:
        return {
            "session_id": self.session_id,
            "draft_path": str(self.draft_path) if self.draft_path else None,
            "changes": [item.to_mapping() for item in self.changes],
            "analysis": self.analysis.to_mapping(),
        }
