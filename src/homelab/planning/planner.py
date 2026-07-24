from __future__ import annotations

from datetime import datetime
from typing import Any

from ..catalog import Catalog
from ..db import StateStore
from ..models import ApplicationPlan, DomainChange, ExecutionPlan, StorageChange
from ..storage import StorageManager
from ..versions import VersionLockStore, compare_versions


class Planner:
    def __init__(
        self,
        catalog: Catalog,
        config: dict[str, Any],
        state: StateStore,
        versions: VersionLockStore,
        storage: StorageManager,
    ) -> None:
        self.catalog = catalog
        self.config = config
        self.state = state
        self.versions = versions
        self.storage = storage

    def selected(self) -> list[str]:
        requested = [
            app_id
            for app_id, item in self.config.get("apps", {}).items()
            if item.get("selected") and app_id in self.catalog.active()
        ]
        return self.catalog.topological_order(requested)

    def build(self) -> ExecutionPlan:
        selected = self.selected()
        installed = self.state.applications()
        plans: list[ApplicationPlan] = []
        for app_id in selected:
            module = self.catalog.get(app_id)
            current = installed.get(app_id)
            target = self.versions.selected(app_id, self.catalog, self.config)
            if current is None:
                action = "install"
            elif current["version"] != target:
                action = "upgrade" if compare_versions(target, current["version"]) > 0 else "downgrade"
            elif current.get("module_checksum") != module.checksum:
                action = "reconfigure"
            elif not current.get("enabled", True):
                action = "start"
            else:
                action = "unchanged"
            paths, _uses_nas = self.storage.resolve_paths(app_id, self.catalog)
            nas_root = str(self.config["storage"].get("nas_root", ""))
            changes = tuple(
                StorageChange(
                    resource_id=resource.id,
                    backend="nas" if nas_root and paths[resource.id].startswith(nas_root + "/") else "local",
                    path=paths[resource.id],
                    pinned=bool(self.config["storage"].get("pinned")),
                )
                for resource in module.storage
            )
            app_config = self.config.get("apps", {}).get(app_id, {})
            domain_value = str(app_config.get("domain", ""))
            access = str(app_config.get("access", module.proxy.default_access if module.proxy.enabled else "none"))
            domain = DomainChange(domain_value, access) if domain_value else None
            warnings: list[str] = []
            if target != module.versions.recommended:
                warnings.append("La versión seleccionada no es la recomendada por el catálogo")
            if action == "downgrade":
                warnings.append("El downgrade puede requerir una restauración compatible")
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
        return ExecutionPlan(tuple(plans), datetime.now().astimezone().isoformat())

    @staticmethod
    def as_dict(plan: ExecutionPlan) -> dict[str, Any]:
        return {
            "generated_at": plan.generated_at,
            "warnings": list(plan.warnings),
            "applications": [
                {
                    "id": item.app_id,
                    "name": item.name,
                    "action": item.action,
                    "current_version": item.current_version,
                    "target_version": item.target_version,
                    "dependencies": list(item.dependencies),
                    "storage": [
                        {"resource": storage.resource_id, "backend": storage.backend, "path": storage.path, "pinned": storage.pinned}
                        for storage in item.storage
                    ],
                    "domain": {"name": item.domain.domain, "access": item.domain.access} if item.domain else None,
                    "warnings": list(item.warnings),
                }
                for item in plan.applications
            ],
        }
