from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Literal

from ..types import JsonObject, ReadonlyJsonObject


@dataclass(frozen=True, slots=True)
class StorageResource:
    id: str
    env: str
    resource_class: str
    preferred: Literal["local", "nas"]
    local: str
    nas: str
    network_allowed: bool
    write_ids: tuple[tuple[int, int], ...]
    fallback_mode: int


@dataclass(frozen=True, slots=True)
class CapabilitiesDefinition:
    proxy: bool
    dns: bool
    backup: bool
    restore: bool
    host_network: bool


@dataclass(frozen=True, slots=True)
class SecurityDefinition:
    no_new_privileges: bool
    privileged: Literal["never", "optional", "required"]
    capabilities: tuple[str, ...]
    optional_features: tuple[str, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HostPortDefinition:
    protocol: Literal["tcp", "udp"]
    port: int
    scope: Literal["lan", "public"]


@dataclass(frozen=True, slots=True)
class BackupDefinition:
    supported: bool
    consistency: Literal["quiesced", "metadata-only", "unknown"]


@dataclass(frozen=True, slots=True)
class RestoreDefinition:
    supported: bool
    documentation: str


@dataclass(frozen=True, slots=True)
class HealthDefinition:
    strategy: Literal["compose", "hook"]
    timeout: int


@dataclass(frozen=True, slots=True)
class AccessDefinition:
    protocol: str
    direct_port: int | None


@dataclass(frozen=True, slots=True)
class CredentialFieldDefinition:
    label: str
    source: Literal["secret", "config", "literal"]
    key: str
    default: str = ""
    fallback_config: str = ""


@dataclass(frozen=True, slots=True)
class CredentialsDefinition:
    mode: Literal["onboarding", "generated", "none"]
    onboarding_note: str
    fields: tuple[CredentialFieldDefinition, ...]


@dataclass(frozen=True, slots=True)
class ProxyDefinition:
    enabled: bool
    host: str = ""
    port: int = 0
    scheme: str = "http"
    websocket: bool = False
    default_access: Literal["public", "lan", "none"] = "none"


def deployment_checksum(module_checksum: str, app_config: ReadonlyJsonObject) -> str:
    """Combina el módulo con opciones que modifican el Compose desplegado."""
    features = sorted({str(item) for item in app_config.get("features", [])})
    payload = json.dumps(
        {"module_checksum": module_checksum, "features": features},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True, slots=True)
class ApplicationModule:
    id: str
    name: str
    description: str
    category: str
    status: str
    homepage: str
    order: int
    required_dependencies: tuple[str, ...]
    optional_dependencies: tuple[str, ...]
    capabilities: CapabilitiesDefinition
    security: SecurityDefinition
    storage: tuple[StorageResource, ...]
    host_ports: tuple[HostPortDefinition, ...]
    proxy: ProxyDefinition
    dns_prefix: str
    backup: BackupDefinition
    restore: RestoreDefinition
    health: HealthDefinition
    access: AccessDefinition
    credentials: CredentialsDefinition
    hooks: dict[str, Path]
    versions: "VersionManifest"
    module_dir: Path
    compose_file: Path
    checksum: str
    raw: JsonObject = field(repr=False)

@dataclass(frozen=True, slots=True)
class ImageDefinition:
    name: str
    reference: str
    versioned: bool


@dataclass(frozen=True, slots=True)
class VersionManifest:
    recommended: str
    provider_type: str
    repository: str
    channel: str
    include_prereleases: bool
    strip_prefix: str
    append_suffix: str
    latest_requires_confirmation: bool
    version_env: str
    images: tuple[ImageDefinition, ...]
    minimum_supported: str
    maximum_supported: str
    notes: tuple[str, ...]
