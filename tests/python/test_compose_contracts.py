from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from homelab.catalog import Catalog

ROOT = Path(__file__).resolve().parents[2]
VAR_RE = re.compile(r"(?<!\$)\$\{([A-Z][A-Z0-9_]*)(?::[?+\-][^}]*)?}")
RESOURCE_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]*_(?:MEMORY|PIDS)_LIMIT$")


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog(ROOT / "apps").load()


@pytest.mark.parametrize("app_id", sorted(Catalog(ROOT / "apps").load().active()))
def test_active_compose_files_have_a_stable_project_and_service_model(app_id: str, catalog: Catalog) -> None:
    module = catalog.get(app_id)
    compose = yaml.safe_load(module.compose_file.read_text(encoding="utf-8"))

    assert compose["name"] == app_id
    assert isinstance(compose.get("services"), dict) and compose["services"]
    for service_name, service in compose["services"].items():
        assert isinstance(service_name, str) and service_name
        assert isinstance(service, dict)
        image = service.get("image")
        if image is not None:
            assert isinstance(image, str)
            assert not re.search(r"(?::|/)latest(?:@|$)", image)
        for volume in service.get("volumes", []) or []:
            if isinstance(volume, dict) and volume.get("type") == "bind":
                assert volume.get("bind", {}).get("create_host_path") is False


@pytest.mark.parametrize("app_id", sorted(Catalog(ROOT / "apps").load().active()))
def test_compose_variables_are_declared_by_module_or_runtime(app_id: str, catalog: Catalog) -> None:
    module = catalog.get(app_id)
    compose_raw = module.compose_file.read_text(encoding="utf-8")
    variables = set(VAR_RE.findall(compose_raw))
    storage_variables = {resource.env for resource in module.storage}
    runtime_variables = {"TZ", "PROXY_NETWORK", "PROXY_NETWORK_NAME", "APP_VERSION"}
    configure_hook = module.hooks.get("configure")
    configure_text = configure_hook.read_text(encoding="utf-8") if configure_hook else ""

    undeclared = {
        variable
        for variable in variables - storage_variables - runtime_variables
        if f"{variable}=" not in configure_text and not RESOURCE_VAR_RE.fullmatch(variable)
    }
    assert undeclared == set()


def test_database_storage_is_never_network_backed(catalog: Catalog) -> None:
    for app_id, module in catalog.active().items():
        for resource in module.storage:
            if resource.resource_class == "database":
                assert resource.preferred == "local", f"{app_id}/{resource.id}"
                assert resource.network_allowed is False, f"{app_id}/{resource.id}"
