from __future__ import annotations

from pathlib import Path

from homelab.catalog import Catalog
from homelab.config import default_config
from homelab.context import AppContext
from homelab.db import StateStore
from homelab.models import InstalledApplication
from homelab.planning import Planner
from homelab.runner import CommandRunner
from homelab.storage import StorageManager
from homelab.versions import VersionLockStore

ROOT = Path(__file__).resolve().parents[2]


def test_catalog_has_eight_active_modules_and_topological_dependencies() -> None:
    catalog = Catalog(ROOT / "apps").load()
    assert len(catalog.active()) == 8
    order = catalog.topological_order(["immich"])
    assert order.index("nginx-proxy-manager") < order.index("immich")


def test_module_checksum_ignores_readme(tmp_path: Path) -> None:
    import shutil
    shutil.copytree(ROOT / "apps", tmp_path / "apps")
    target = tmp_path / "apps" / "omnitools"
    first = Catalog(tmp_path / "apps").load().get("omnitools").checksum
    with (target / "README.md").open("a", encoding="utf-8") as handle:
        handle.write("\nCambio documental.\n")
    second = Catalog(tmp_path / "apps").load().get("omnitools").checksum
    assert first == second


def test_planner_adds_required_dependencies(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    context = AppContext.build(ROOT)
    context.paths.prepare()
    config = default_config("tester", home)
    config["local_root"] = str(home / "dockers")
    catalog = Catalog(ROOT / "apps").load()
    for app_id, module in catalog.active().items():
        config["apps"][app_id] = {"selected": app_id == "immich", "version": module.versions.recommended, "domain": "", "access": "none", "uses_nas": False, "storage_paths": {}}
    storage = StorageManager(context, config, CommandRunner(dry_run=True))
    lock = VersionLockStore(context.paths.versions_lock, "4.0.0")
    with StateStore(context.paths.state_db, context.paths.legacy_state_file) as state:
        plan = Planner(catalog, config, state, lock, storage).build()
    ids = [item.app_id for item in plan.applications]
    assert "immich" in ids and "nginx-proxy-manager" in ids


def test_planner_action_distinguishes_version_direction_checksum_and_enabled_state() -> None:
    current = InstalledApplication(
        app_id="demo",
        version="2.0.0",
        enabled=True,
        uses_nas=False,
        module_schema=4,
        module_checksum="expected",
        storage_paths={},
        image_lock=(),
        installed_at=None,
        updated_at=None,
    )
    assert Planner._action(current, "3.0.0", "expected") == "upgrade"
    assert Planner._action(current, "1.0.0", "expected") == "downgrade"
    assert Planner._action(current, "2.0.0", "different") == "reconfigure"
    assert Planner._action(current, "2.0.0", "expected") == "unchanged"

