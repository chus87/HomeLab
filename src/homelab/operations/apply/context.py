from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ...models import ApplicationPlan, InstalledApplication
from ...types import JsonObject


@dataclass(slots=True)
class ApplyTransaction:
    """Mutable state scoped to one application apply transaction."""

    operation_id: str
    plan: ApplicationPlan
    installed: InstalledApplication | None
    config_snapshot: JsonObject
    lock_snapshot: JsonObject
    secret_snapshot: tuple[Path, bytes | None]
    app_dir: Path
    app_dir_existed: bool
    project_snapshot: Path
    safety_backup: JsonObject | None = None
    deployment_started: bool = False
    storage_existence: dict[str, bool] = field(default_factory=dict)
    storage_paths: dict[str, str] = field(default_factory=dict)
    uses_nas: bool = False
    image_lock: list[dict[str, str]] = field(default_factory=list)


MANAGED_PROJECT_ITEMS = (
    "compose.yaml",
    "compose.lock.yaml",
    "compose.features.yaml",
    ".env",
    ".secrets",
    "module.json",
    "versions.json",
    "nginx-advanced.conf",
)
