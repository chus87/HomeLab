from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands import configuration as command_config
from homelab.config import ConfigStore, _json_object, default_config, migrate_config
from homelab.config_migrations import (
    _merge_defaults,
    _migrate_to,
    migrate_config as migrate_raw,
)
from homelab.config_validation import validate_config
from homelab.errors import ConfigurationError, ValidationError
from homelab.models.configuration import (
    ApplicationSettings,
    HomelabSettings,
    MigrationSettings,
    ScheduleSettings,
    _mapping,
    _string_mapping,
    settings_from_json,
    settings_to_json,
)
from homelab.use_cases.configuration import ConfigurationUseCase, NetworkDetection, parse_network


def nested(data: dict[str, object], path: str, value: object) -> dict[str, object]:
    result = deepcopy(data)
    target = result
    parts = path.split(".")
    for part in parts[:-1]:
        target = target[part]  # type: ignore[assignment,index]
    target[parts[-1]] = value
    return result


def valid(tmp_path: Path) -> dict[str, object]:
    return default_config("tester", tmp_path)


def test_config_store_all_read_write_update_paths(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "config.json"
    store = ConfigStore(path, "tester", tmp_path)
    first = store.load()
    assert path.exists() and first["user"] == "tester"
    assert store.load_settings().user == "tester"

    first["timezone"] = "UTC"
    store.save(first)  # type: ignore[arg-type]
    assert store.data["timezone"] == "UTC"
    settings = store.load_settings()
    store.save_settings(settings)

    result = store.update(lambda data: {**data, "timezone": "Europe/Paris"})
    assert result["timezone"] == "Europe/Paris"
    typed = store.update_settings(lambda current: HomelabSettings(
        schema_version=current.schema_version,
        user=current.user,
        timezone="UTC",
        local_root=current.local_root,
        admin=current.admin,
        storage=current.storage,
        backup=current.backup,
        network=current.network,
        duckdns=current.duckdns,
        schedules=current.schedules,
        applications=current.applications,
        migration=current.migration,
    ))
    assert typed.timezone == "UTC"

    with pytest.raises(ConfigurationError):
        _json_object([], label="x")
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="No se puede leer"):
        store.load()
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="objeto"):
        store.load()


def test_config_store_backup_existing_and_symlink_guard(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "config.json"
    legacy = {"schema_version": 3, "user": "tester", "local_root": str(tmp_path / "dockers")}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    store = ConfigStore(path, "tester", tmp_path)
    store.load()
    backup = path.with_name("config.json.before-v4")
    assert backup.exists()
    backup.write_text("keep", encoding="utf-8")
    path.write_text(json.dumps(legacy), encoding="utf-8")
    store.load()
    assert backup.read_text(encoding="utf-8") == "keep"

    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises((ConfigurationError, ValidationError)):
        ConfigStore(link, "tester", tmp_path).load()


def test_migrations_preserve_extra_normalize_scalar_app_and_reject_versions(tmp_path: Path) -> None:
    defaults = default_config("tester", tmp_path)
    merged = _merge_defaults({"extra": {"x": 1}}, {"a": 1})
    assert merged == {"a": 1, "extra": {"x": 1}}
    assert _merge_defaults("kept", "default") == "kept"
    assert _merge_defaults(None, "default") == "default"

    with pytest.raises(ConfigurationError):
        _migrate_to({"schema_version": True}, 2, defaults)
    unchanged = _migrate_to({"schema_version": 4, "x": 1}, 3, defaults)
    assert unchanged == {"schema_version": 4, "x": 1}
    exact_target = _migrate_to({"schema_version": 2, "x": 1}, 2, {"schema_version": 2, "added": True})
    assert exact_target == {"schema_version": 2, "x": 1}
    upgraded_once = _migrate_to({"schema_version": 1}, 2, defaults)
    assert upgraded_once["schema_version"] == 2

    migrated = migrate_config(
        {"schema_version": 1, "apps": {"demo": "invalid"}, "extra": "preserved"},
        "tester",
        tmp_path,
    )
    assert migrated["apps"]["demo"]["selected"] is False  # type: ignore[index]
    assert migrated["extra"] == "preserved"
    assert migrated["migration"] == {"imported_from": 1}

    migrated = migrate_config({"schema_version": 1, "apps": []}, "tester", tmp_path)
    assert migrated["apps"] == {}
    target = migrate_config(default_config("tester", tmp_path), "tester", tmp_path)
    assert "migration" not in target

    for version in (0, 5, True, "4"):
        with pytest.raises(ConfigurationError):
            migrate_raw({"schema_version": version}, "tester", tmp_path, default_config)  # type: ignore[arg-type]


def test_validation_complete_negative_matrix(tmp_path: Path) -> None:
    base = valid(tmp_path)
    cases: list[tuple[str, object]] = [
        ("schema_version", 3),
        ("user", 1),
        ("timezone", None),
        ("local_root", "relative"),
        ("admin", []),
        ("admin.user", "bad user!"),
        ("admin.email", 1),
        ("storage", []),
        ("storage.mode", "bad"),
        ("storage.active_backend", "bad"),
        ("storage.pinned", 1),
        ("storage.nas_mount", 1),
        ("backup", []),
        ("backup.backend", "bad"),
        ("backup.restic_repository", 1),
        ("backup.restic_password_file", 1),
        ("backup.verify_after_backup", 1),
        ("network", []),
        ("network.server_ip", 1),
        ("network.proxy_name", "bad name!"),
        ("duckdns", []),
        ("duckdns.base_domain", 1),
        ("duckdns.enabled", 1),
        ("schedules", []),
        ("schedules.backup_days", []),
        ("schedules.backup_days", ["Bad"]),
        ("schedules.system_update_day", "Bad"),
        ("schedules.backup_time", "24:00"),
        ("schedules.system_update_time", "bad"),
        ("schedules.retention", True),
        ("schedules.retention", 0),
        ("apps", []),
    ]
    for path, value in cases:
        with pytest.raises(ValidationError), pytest.raises(Exception) if False else _nullcontext():
            validate_config(nested(base, path, value))

    bad = deepcopy(base); bad["unknown"] = 1
    with pytest.raises(ValidationError, match="Claves desconocidas"):
        validate_config(bad)
    bad = deepcopy(base); bad["migration"] = []
    with pytest.raises(ValidationError): validate_config(bad)
    bad = deepcopy(base); bad["migration"] = {"extra": 1}
    with pytest.raises(ValidationError): validate_config(bad)
    for value in (True, 0, "1"):
        bad = deepcopy(base); bad["migration"] = {"imported_from": value}
        with pytest.raises(ValidationError): validate_config(bad)

    for section, key in (("admin", "extra"), ("storage", "nas_root"), ("backup", "restic_repository"), ("network", "server_ip"), ("duckdns", "enabled"), ("schedules", "retention")):
        bad = deepcopy(base)
        if section == "admin":
            bad[section][key] = "x"  # type: ignore[index]
        else:
            del bad[section][key]  # type: ignore[index]
        with pytest.raises(ValidationError): validate_config(bad)


def _nullcontext():
    from contextlib import nullcontext
    return nullcontext()


def test_validation_all_application_failures_and_minimum_retention(tmp_path: Path) -> None:
    base = valid(tmp_path)
    base["schedules"]["retention"] = 1  # type: ignore[index]
    validate_config(base)
    template = {
        "selected": True, "version": "1", "domain": "", "access": "none",
        "uses_nas": False, "storage_paths": {}, "features": [],
    }
    invalid: list[tuple[str, object]] = [
        ("Bad_ID", template),
        ("demo", []),
        ("demo", {**template, "extra": 1}),
        ("demo", {k:v for k,v in template.items() if k != "selected"}),
        ("demo", {**template, "selected": 1}),
        ("demo", {**template, "version": 1}),
        ("demo", {**template, "domain": 1}),
        ("demo", {**template, "uses_nas": 1}),
        ("demo", {**template, "access": "bad"}),
        ("demo", {**template, "features": "x"}),
        ("demo", {**template, "features": ["x", "x"]}),
        ("demo", {**template, "features": ["Bad_"]}),
        ("demo", {**template, "storage_paths": []}),
        ("demo", {**template, "storage_paths": {"Bad_": "/x"}}),
        ("demo", {**template, "storage_paths": {"data": "relative"}}),
        ("demo", {**template, "storage_paths": {"data": 1}}),
    ]
    for app_id, app in invalid:
        data = deepcopy(base); data["apps"] = {app_id: app}
        with pytest.raises(ValidationError): validate_config(data)


def test_configuration_models_all_remaining_guards(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="clave no textual"):
        _mapping({1: "x"}, field_name="x")
    with pytest.raises(ValueError, match="únicamente texto"):
        _string_mapping({"x": 1}, field_name="x")
    with pytest.raises(ValueError): ScheduleSettings.from_mapping({"backup_days": "Tue"})
    with pytest.raises(ValueError): ScheduleSettings.from_mapping({"backup_days": ["Bad"]})
    schedule = ScheduleSettings.from_mapping({"backup_days": []})
    assert schedule.backup_days == ("Tue", "Fri")
    with pytest.raises(ValueError): ApplicationSettings.from_mapping({"features": "x"})
    app = ApplicationSettings.from_mapping({"features": ["b", "a", "a"]})
    assert app.features == ("a", "b") and app.deployment_mapping() == app.to_mapping()
    assert MigrationSettings.from_mapping({"imported_from": True}).imported_from is None
    assert MigrationSettings().to_mapping() == {}

    data = valid(tmp_path)
    settings = settings_from_json(data)
    assert settings.application("missing").selected is False
    assert settings.selected_application_ids() == ()
    assert settings_to_json(settings) == data
    assert "migration" not in settings.to_mapping()
    data["migration"] = {"imported_from": 3}
    settings = settings_from_json(data)
    assert settings.to_mapping()["migration"] == {"imported_from": 3}


def test_configuration_use_case_nested_path_and_invalid_network_tokens(tmp_path: Path) -> None:
    settings = settings_from_json(valid(tmp_path))
    case = ConfigurationUseCase()
    assert case.set_network(settings, NetworkDetection()) is settings
    changed = case.set_network(settings, NetworkDetection("192.168.1.2", "eth0", "192.168.1.0/24"))
    assert changed.network.server_ip == "192.168.1.2"
    assert case.set_duckdns(settings, base_domain="").duckdns.enabled is False
    assert case.set_admin(settings, user="root", email="a@b").admin.user == "root"
    with pytest.raises(ValidationError): case.set_backup(settings, backend="bad", repository="", password_file="")
    with pytest.raises(ValidationError): case.set_json_path(settings, path=(), value="x")
    with pytest.raises(ValidationError): case.set_json_path(settings, path=("timezone", "x"), value="x")
    nested_settings = case.set_json_path(settings, path=("apps", "demo", "selected"), value=True)
    assert nested_settings.application("demo").selected is True

    parsed = parse_network("default via 1.1.1.1 dev eth0 src 10.0.0.2", "bad 999.1.1.1/24 10.0.0.2/24")
    assert parsed.server_ip == "10.0.0.2" and parsed.interface == "eth0" and parsed.lan_subnet == "10.0.0.0/24"
    parsed = parse_network("src", "")
    assert parsed.server_ip == ""


def test_edit_invalid_json_and_non_object(tmp_path: Path, monkeypatch) -> None:
    runtime = SimpleNamespace(
        context=SimpleNamespace(output_json=True, output_json_lines=False),
        config=valid(tmp_path),
        ui=SimpleNamespace(json=lambda value: None),
        config_store=SimpleNamespace(save=lambda value: None),
    )
    class Runner:
        value = "{"
        def run(self, command, capture=False):
            Path(command[-1]).write_text(self.value, encoding="utf-8")
    runner = Runner(); runtime.runner = runner
    monkeypatch.setenv("EDITOR", "editor")
    with pytest.raises(ConfigurationError): command_config._edit_config(runtime, dry_run=False)
    runner.value = "[]"
    with pytest.raises(ValidationError): command_config._edit_config(runtime, dry_run=False)
