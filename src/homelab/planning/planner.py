from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from ..catalog import Catalog
from ..models import ApplicationPlan, DomainChange, ExecutionPlan, PlanPreconditions, StorageChange
from ..models.application import deployment_checksum
from ..models.configuration import HomelabSettings
from ..ports import PlanStateRepository
from ..storage import StorageManager
from ..versions import VersionLockStore, compare_versions


def _digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _state_projection(applications: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    fields = ("version", "enabled", "uses_nas", "module_schema", "module_checksum", "storage_paths", "image_lock")
    return {
        app_id: {field: item.get(field) for field in fields}
        for app_id, item in sorted(applications.items())
    }


def compute_plan_preconditions(
    catalog: Catalog,
    config: Mapping[str, Any],
    state: PlanStateRepository,
    versions: VersionLockStore,
) -> PlanPreconditions:
    catalog_projection = {
        app_id: {
            "checksum": module.checksum,
            "schema_version": module.raw.get("schema_version"),
            "recommended": module.versions.recommended,
        }
        for app_id, module in sorted(catalog.modules.items())
    }
    return PlanPreconditions(
        config_sha256=_digest(config),
        lock_sha256=_digest(versions.data),
        catalog_sha256=_digest(catalog_projection),
        state_sha256=_digest(_state_projection(state.applications())),
    )


class Planner:
    def __init__(
        self,
        catalog: Catalog,
        config: dict[str, Any],
        state: PlanStateRepository,
        versions: VersionLockStore,
        storage: StorageManager,
    ) -> None:
        self.catalog = catalog
        self.config = config
        self.settings = HomelabSettings.from_mapping(config)
        self.state = state
        self.versions = versions
        self.storage = storage

    def selected(self) -> list[str]:
        requested = [
            app_id
            for app_id in self.settings.selected_application_ids()
            if app_id in self.catalog.active()
        ]
        return self.catalog.topological_order(requested)

    def preconditions(self) -> PlanPreconditions:
        return compute_plan_preconditions(self.catalog, self.config, self.state, self.versions)

    def build(self) -> ExecutionPlan:
        selected = self.selected()
        installed = self.state.applications()
        plans: list[ApplicationPlan] = []
        for app_id in selected:
            module = self.catalog.get(app_id)
            current = installed.get(app_id)
            app_settings = self.settings.application(app_id)
            app_config = app_settings.deployment_mapping()
            target = self.versions.selected(app_id, self.catalog, self.config)
            desired_checksum = deployment_checksum(module.checksum, app_config)
            if current is None:
                action = "install"
            elif current["version"] != target:
                action = "upgrade" if compare_versions(target, current["version"]) > 0 else "downgrade"
            elif current.get("module_checksum") != desired_checksum:
                action = "reconfigure"
            elif not current.get("enabled", True):
                action = "start"
            else:
                action = "unchanged"
            paths, _uses_nas = self.storage.resolve_paths(app_id, self.catalog)
            nas_root = self.settings.storage.nas_root
            changes = tuple(
                StorageChange(
                    resource_id=resource.id,
                    backend="nas" if nas_root and paths[resource.id].startswith(nas_root + "/") else "local",
                    path=paths[resource.id],
                    pinned=self.settings.storage.pinned,
                )
                for resource in module.storage
            )
            domain = DomainChange(app_settings.domain, app_settings.access) if app_settings.domain else None
            warnings: list[str] = []
            if target != module.versions.recommended:
                warnings.append("La versión seleccionada no es la recomendada por el catálogo")
            if action == "downgrade":
                warnings.append("El downgrade puede requerir una restauración compatible")
            input_sha256 = _digest(
                {
                    "application": app_config,
                    "network": self.config.get("network", {}),
                    "storage": self.config.get("storage", {}),
                    "admin": self.config.get("admin", {}),
                }
            )
            plans.append(
                ApplicationPlan(
                    app_id=app_id,
                    name=module.name,
                    action=action,
                    current_version=current["version"] if current else None,
                    target_version=target,
                    dependencies=module.required_dependencies,
                    storage=changes,
                    domain=domain,
                    warnings=tuple(warnings),
                    input_sha256=input_sha256,
                    desired_checksum=desired_checksum,
                )
            )
        selected_set = set(selected)
        for app_id, current in installed.items():
            if current and current.get("enabled") and app_id not in selected_set and app_id in self.catalog.modules:
                module = self.catalog.get(app_id)
                plans.append(
                    ApplicationPlan(
                        app_id=app_id,
                        name=module.name,
                        action="stop",
                        current_version=current["version"],
                        target_version=current["version"],
                        dependencies=module.required_dependencies,
                        storage=tuple(),
                        domain=None,
                    )
                )
        return ExecutionPlan(
            tuple(plans),
            datetime.now().astimezone().isoformat(),
            preconditions=self.preconditions(),
            plan_id=f"plan-{uuid.uuid4().hex}",
        )

    @staticmethod
    def as_dict(plan: ExecutionPlan) -> dict[str, Any]:
        return plan.as_dict()
