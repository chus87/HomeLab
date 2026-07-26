from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime

from ..catalog import Catalog
from ..models import (
    ApplicationPlan,
    DomainChange,
    ExecutionPlan,
    InstalledApplication,
    PlanPreconditions,
    StorageChange,
)
from ..models.application import deployment_checksum
from ..models.configuration import HomelabSettings
from ..ports import PlanStateRepository
from ..storage import StorageManager
from ..types import JsonObject
from ..versions import VersionLockStore, compare_versions


def _digest(value: object) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _state_projection(applications: Sequence[InstalledApplication]) -> dict[str, object]:
    return {
        item.app_id: {
            "version": item.version,
            "enabled": item.enabled,
            "uses_nas": item.uses_nas,
            "module_schema": item.module_schema,
            "module_checksum": item.module_checksum,
            "storage_paths": dict(item.storage_paths),
            "image_lock": [image.to_mapping() for image in item.image_lock],
        }
        for item in sorted(applications, key=lambda app: app.app_id)
    }


def compute_plan_preconditions(
    catalog: Catalog,
    config: Mapping[str, object],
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
        state_sha256=_digest(_state_projection(state.installed_applications())),
    )


class Planner:
    def __init__(
        self,
        catalog: Catalog,
        config: JsonObject,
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
        installed = {item.app_id: item for item in self.state.installed_applications()}
        plans = [self._build_selected_plan(app_id, installed.get(app_id)) for app_id in selected]
        plans.extend(self._build_stop_plans(installed, set(selected)))
        return ExecutionPlan(
            tuple(plans),
            datetime.now().astimezone().isoformat(),
            preconditions=self.preconditions(),
            plan_id=f"plan-{uuid.uuid4().hex}",
        )

    def _build_selected_plan(
        self,
        app_id: str,
        current: InstalledApplication | None,
    ) -> ApplicationPlan:
        module = self.catalog.get(app_id)
        app_settings = self.settings.application(app_id)
        app_config = app_settings.deployment_mapping()
        target = self.versions.selected(app_id, self.catalog, self.config)
        desired_checksum = deployment_checksum(module.checksum, app_config)
        action = self._action(current, target, desired_checksum)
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
        return ApplicationPlan(
            app_id=app_id,
            name=module.name,
            action=action,
            current_version=current.version if current else None,
            target_version=target,
            dependencies=module.required_dependencies,
            storage=changes,
            domain=domain,
            warnings=tuple(warnings),
            input_sha256=input_sha256,
            desired_checksum=desired_checksum,
        )

    @staticmethod
    def _action(
        current: InstalledApplication | None,
        target: str,
        desired_checksum: str,
    ) -> str:
        if current is None:
            return "install"
        if current.version != target:
            return "upgrade" if compare_versions(target, current.version) > 0 else "downgrade"
        if current.module_checksum != desired_checksum:
            return "reconfigure"
        if not current.enabled:
            return "start"
        return "unchanged"

    def _build_stop_plans(
        self,
        installed: Mapping[str, InstalledApplication],
        selected: set[str],
    ) -> list[ApplicationPlan]:
        plans: list[ApplicationPlan] = []
        for app_id, current in installed.items():
            if not current.enabled or app_id in selected or app_id not in self.catalog.modules:
                continue
            module = self.catalog.get(app_id)
            plans.append(
                ApplicationPlan(
                    app_id=app_id,
                    name=module.name,
                    action="stop",
                    current_version=current.version,
                    target_version=current.version,
                    dependencies=module.required_dependencies,
                    storage=(),
                    domain=None,
                )
            )
        return plans

    @staticmethod
    def as_dict(plan: ExecutionPlan) -> JsonObject:
        return plan.as_dict()
