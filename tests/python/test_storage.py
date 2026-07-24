from __future__ import annotations

from pathlib import Path

from homelab.catalog import Catalog
from homelab.config import default_config
from homelab.context import AppContext
from homelab.runner import CommandRunner
from homelab.storage import StorageManager

ROOT = Path(__file__).resolve().parents[2]


def build(tmp_path: Path, monkeypatch, backend: str):
    home = tmp_path / "home"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    context = AppContext.build(ROOT, dry_run=True)
    config = default_config("tester", home)
    config["local_root"] = str(home / "dockers")
    config["storage"]["active_backend"] = backend
    config["storage"]["pinned"] = True
    if backend == "nas":
        config["storage"].update({"mode": "hybrid", "nas_mount": str(tmp_path / "nas"), "nas_root": str(tmp_path / "nas/dockers"), "backup_root": str(tmp_path / "nas/dockers/backups")})
    catalog = Catalog(ROOT / "apps").load()
    for app_id, module in catalog.active().items():
        config["apps"][app_id] = {"selected": False, "version": module.versions.recommended, "domain": "", "access": "none", "uses_nas": False, "storage_paths": {}}
    return StorageManager(context, config, CommandRunner(dry_run=True)), catalog, home


def test_no_nas_uses_local_fallback_for_all_apps(tmp_path: Path, monkeypatch) -> None:
    storage, catalog, home = build(tmp_path, monkeypatch, "local")
    for app_id in catalog.active():
        paths, uses_nas = storage.resolve_paths(app_id, catalog)
        assert not uses_nas
        assert all(path.startswith(str(home / "dockers" / app_id / "data")) for path in paths.values())


def test_hybrid_keeps_databases_local(tmp_path: Path, monkeypatch) -> None:
    storage, catalog, home = build(tmp_path, monkeypatch, "nas")
    paths, uses_nas = storage.resolve_paths("immich", catalog)
    assert uses_nas
    module = catalog.get("immich")
    for resource in module.storage:
        if resource.resource_class == "database":
            assert paths[resource.id].startswith(str(home / "dockers"))
