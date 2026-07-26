from __future__ import annotations

import json
from pathlib import Path

import pytest

from homelab.catalog import Catalog
from homelab.errors import ConfigurationError, ValidationError
from homelab.versions import (
    LOCK_SCHEMA_VERSION,
    VersionLockStore,
    compare_versions,
    default_lock,
    image_references,
    migrate_lock,
    normalize_version,
    validate_lock,
)

ROOT = Path(__file__).resolve().parents[2]


def test_normalize_and_compare_versions_cover_semantic_and_fallback_ordering() -> None:
    assert normalize_version(" v1.2 ", strip_prefix="v", append_suffix="-alpine") == "1.2-alpine"
    assert normalize_version("1.2-alpine", append_suffix="-alpine") == "1.2-alpine"
    assert compare_versions("v1.10", "1.2") == 1
    assert compare_versions("not-a-version-b", "not-a-version-a") == 1
    assert compare_versions("same", "same") == 0


def test_migrate_lock_normalizes_legacy_images_without_mutating_input() -> None:
    source = {
        "schema_version": 1,
        "generated_at": "old",
        "apps": {
            "demo": {
                "version": 2,
                "images": ["repo/demo:2", {"reference": "repo/sidecar:2", "service": "sidecar"}],
            }
        },
    }

    migrated = migrate_lock(source)

    assert migrated["schema_version"] == LOCK_SCHEMA_VERSION
    assert migrated["apps"] == {
        "demo": {
            "version": "2",
            "module_checksum": "",
            "images": [
                {
                    "service": "",
                    "reference": "repo/demo:2",
                    "resolved": "repo/demo:2",
                    "image_id": "",
                },
                {
                    "service": "sidecar",
                    "reference": "repo/sidecar:2",
                    "resolved": "repo/sidecar:2",
                    "image_id": "",
                },
            ],
        }
    }
    assert source["schema_version"] == 1
    assert migrate_lock(migrated) == migrated


@pytest.mark.parametrize(
    "value",
    [
        {"schema_version": True, "apps": {}},
        {"schema_version": LOCK_SCHEMA_VERSION + 1, "apps": {}},
        {"schema_version": 1, "apps": []},
        {"schema_version": 1, "apps": {"demo": []}},
        {"schema_version": 1, "apps": {"demo": {"images": {}}}},
    ],
)
def test_migrate_lock_rejects_invalid_shapes(value: dict[str, object]) -> None:
    with pytest.raises(ConfigurationError):
        migrate_lock(value)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda data: data.update(schema_version=3),
        lambda data: data.update(extra=True),
        lambda data: data.update(apps=[]),
        lambda data: data["apps"].update(demo={"version": "1"}),
        lambda data: data["apps"].update(
            demo={"version": "1", "module_checksum": "x", "images": {}}
        ),
        lambda data: data["apps"].update(
            demo={"version": "1", "module_checksum": "x", "images": [{}]}
        ),
    ],
)
def test_validate_lock_rejects_unknown_or_incomplete_data(mutation) -> None:
    data = default_lock()
    mutation(data)
    with pytest.raises(ValidationError):
        validate_lock(data)


def test_store_loads_missing_file_and_returns_defensive_copy(tmp_path: Path) -> None:
    path = tmp_path / "versions.lock.json"
    store = VersionLockStore(path, "9.9")

    loaded = store.load()
    loaded["schema_version"] = 1

    assert path.is_file()
    assert store.data["schema_version"] == LOCK_SCHEMA_VERSION
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == LOCK_SCHEMA_VERSION


def test_store_migrates_and_preserves_one_legacy_backup(tmp_path: Path) -> None:
    path = tmp_path / "versions.lock.json"
    legacy = {"schema_version": 1, "apps": {"demo": {"version": "1", "images": []}}}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    store = VersionLockStore(path, "9.9")

    first = store.load()
    backup = path.with_name("versions.lock.json.v31-backup")
    original_backup = backup.read_bytes()
    second = store.load()

    assert first == second
    assert json.loads(original_backup)["schema_version"] == 1
    assert backup.read_bytes() == original_backup
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_store_rejects_unreadable_or_non_object_json(tmp_path: Path) -> None:
    path = tmp_path / "versions.lock.json"
    path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="objeto"):
        VersionLockStore(path, "1").load()
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="No se puede leer"):
        VersionLockStore(path, "1").load()


def test_selected_prefers_config_then_lock_then_recommended(tmp_path: Path) -> None:
    catalog = Catalog(ROOT / "apps").load()
    path = tmp_path / "versions.lock.json"
    store = VersionLockStore(path, "1")
    store.data = {
        **default_lock(),
        "apps": {"pihole": {"version": "locked", "module_checksum": "", "images": []}},
    }

    assert store.selected("pihole", catalog, {"apps": {"pihole": {"version": "configured"}}}) == "configured"
    assert store.selected("pihole", catalog, {"apps": {}}) == "locked"
    store.data = default_lock()
    assert store.selected("pihole", catalog, {"apps": {}}) == catalog.get("pihole").versions.recommended


def test_save_and_update_app_validate_and_persist_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "versions.lock.json"
    store = VersionLockStore(path, "2.0")
    data = default_lock()
    data["apps"] = {
        "demo": {"version": "1", "module_checksum": "abc", "images": []}
    }

    store.save(data)
    data["apps"] = {}
    store.update_app(
        "demo",
        "2",
        "def",
        [{"service": "demo", "reference": "demo:2", "resolved": "demo@sha256:x", "image_id": "x"}],
    )

    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["apps"]["demo"]["version"] == "2"
    assert persisted["apps"]["demo"]["images"][0]["resolved"] == "demo@sha256:x"
    assert persisted["installer_version"] == "2.0"
    assert persisted["generated_at"]


def test_image_references_substitute_only_versioned_images() -> None:
    module = Catalog(ROOT / "apps").load().get("pihole")
    references = image_references(module, "2099.1")

    assert len(references) == len(module.versions.images)
    for definition, reference in zip(module.versions.images, references, strict=True):
        expected = definition.reference.replace("{version}", "2099.1") if definition.versioned else definition.reference
        assert reference == expected
