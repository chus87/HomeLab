from __future__ import annotations

import json
import sqlite3
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import jsonschema
import pytest

from homelab.config import ConfigStore, default_config, migrate_config
from homelab.config_migrations import (
    migrate_v1_to_v2,
    migrate_v2_to_v3,
    migrate_v3_to_v4,
)
from homelab.config_validation import validate_config
from homelab.db import StateStore
from homelab.db.unit_of_work import UnitOfWork
from homelab.errors import CommandError, ConfigurationError, RollbackError, ValidationError
from homelab.integrations.dto import (
    DockerContainerState,
    DockerImageRecord,
    GitHubRelease,
    NpmCertificate,
    NpmDnsProvider,
    NpmProxyHost,
    require_object,
    require_object_list,
)
from homelab.integrations.github import GitHubReleaseClient
from homelab.integrations.http import HttpClient
from homelab.integrations.npm import NpmClient, ProxyHostRequest
from homelab.operations.history import OperationCoordinator
from homelab.paths import calling_user, ensure_not_symlink, managed_child
from homelab.use_cases.plan import load_saved_plan
from homelab.models import (
    ApplicationPlan,
    ApplicationSettings,
    BackupRecord,
    HomelabSettings,
    InstalledApplication,
)
from homelab.types import JsonObject

FIXTURES = Path(__file__).parent / "fixtures" / "config_migrations"


def _load_fixture(name: str) -> JsonObject:
    loaded = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return cast(JsonObject, loaded)


def test_config_migration_fixture_and_idempotence(tmp_path: Path) -> None:
    source = _load_fixture("v1.json")
    expected = _load_fixture("v4.json")

    migrated = migrate_config(source, "fallback", tmp_path)

    assert migrated == expected
    assert migrate_config(migrated, "fallback", tmp_path) == expected
    assert source["schema_version"] == 1


def test_explicit_migration_steps_preserve_future_sections(tmp_path: Path) -> None:
    defaults = default_config("chus", tmp_path)
    v1: JsonObject = {"schema_version": 1, "custom": {"kept": True}}
    v2 = migrate_v1_to_v2(v1, defaults)
    v3 = migrate_v2_to_v3(v2, defaults)
    v4 = migrate_v3_to_v4(v3, defaults)

    assert v2["schema_version"] == 2
    assert v3["schema_version"] == 3
    assert v4["schema_version"] == 4
    assert v4["custom"] == {"kept": True}
    assert migrate_v3_to_v4(v4, defaults) == v4


@pytest.mark.parametrize("version", [0, 5, True, "4"])
def test_config_migration_rejects_invalid_or_future_versions(tmp_path: Path, version: object) -> None:
    with pytest.raises(ConfigurationError, match="esquema futuro o inválido"):
        migrate_config(cast(JsonObject, {"schema_version": version}), "chus", tmp_path)


def test_settings_are_immutable_and_round_trip(tmp_path: Path) -> None:
    raw = default_config("chus", tmp_path)
    raw["apps"] = {
        "demo": {
            "selected": True,
            "version": "1.2.3",
            "domain": "demo.example.test",
            "access": "lan",
            "uses_nas": True,
            "storage_paths": {"data": "/srv/demo"},
            "features": ["zeta", "alpha", "alpha"],
        }
    }
    settings = HomelabSettings.from_mapping(raw)

    assert settings.selected_application_ids() == ("demo",)
    assert settings.application("demo").features == ("alpha", "zeta")
    assert settings.application("missing").selected is False
    assert settings.to_mapping()["apps"] == {
        "demo": {
            "selected": True,
            "version": "1.2.3",
            "domain": "demo.example.test",
            "access": "lan",
            "uses_nas": True,
            "storage_paths": {"data": "/srv/demo"},
            "features": ["alpha", "zeta"],
        }
    }
    with pytest.raises(TypeError):
        settings.applications["other"] = settings.application("demo")  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        settings.user = "otro"  # type: ignore[misc]

    replacement = ApplicationSettings(False, "2.0", "", "none", False)
    changed = settings.with_application("demo", replacement)
    assert changed.application("demo") == replacement
    assert settings.application("demo").version == "1.2.3"


def test_settings_reject_malformed_values_instead_of_coercing_them(tmp_path: Path) -> None:
    invalid_cases = [
        ("storage.mode", {"storage": {"mode": "invalid"}}),
        ("storage.pinned", {"storage": {"pinned": 1}}),
        ("backup.backend", {"backup": {"backend": "invalid"}}),
        ("schedules.backup_days", {"schedules": {"backup_days": "bad"}}),
        ("schedules.system_update_day", {"schedules": {"system_update_day": "bad"}}),
        ("schedules.retention", {"schedules": {"retention": True}}),
        ("apps.*.access", {"apps": {"demo": {"access": "invalid"}}}),
        ("apps.*.features", {"apps": {"demo": {"features": "bad"}}}),
        ("apps.*.storage_paths", {"apps": {"demo": {"storage_paths": []}}}),
    ]
    for message, sections in invalid_cases:
        raw = default_config("chus", tmp_path)
        for section, value in sections.items():
            current = cast(dict[str, object], raw.get(section, {}))
            current.update(cast(dict[str, object], value))
            raw[section] = cast(JsonObject, current)
        with pytest.raises(ValueError, match=message.replace("*", r"\*")):
            HomelabSettings.from_mapping(raw)


def _mutated_config(tmp_path: Path, path: tuple[str, ...], value: object) -> JsonObject:
    data = default_config("chus", tmp_path)
    current: dict[str, object] = cast(dict[str, object], data)
    for key in path[:-1]:
        current = cast(dict[str, object], current[key])
    current[path[-1]] = value
    return data


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("schema_version",), 3, "schema_version"),
        (("local_root",), "relative", "ruta absoluta"),
        (("admin", "user"), "bad user", "admin.user"),
        (("storage", "mode"), "remote", "storage.mode"),
        (("storage", "active_backend"), "remote", "active_backend"),
        (("storage", "pinned"), 1, "storage.pinned"),
        (("backup", "backend"), "tar", "backup.backend"),
        (("backup", "verify_after_backup"), "yes", "verify_after_backup"),
        (("network", "proxy_name"), "-bad", "proxy_name"),
        (("duckdns", "enabled"), 1, "duckdns.enabled"),
        (("schedules", "backup_days"), [], "backup_days"),
        (("schedules", "backup_time"), "25:00", "Hora programada"),
        (("schedules", "retention"), 0, "retention"),
    ],
)
def test_section_validators_reject_invalid_values(
    tmp_path: Path, path: tuple[str, ...], value: object, message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        validate_config(_mutated_config(tmp_path, path, value))


def test_application_validation_rejects_confusing_shapes(tmp_path: Path) -> None:
    base = default_config("chus", tmp_path)
    invalid_apps = [
        {"Bad_ID": {"selected": True}},
        {"demo": {"selected": "yes"}},
        {"demo": {"selected": True, "unknown": True}},
        {"demo": {"selected": True, "access": "private"}},
        {"demo": {"selected": True, "features": ["x", "x"]}},
        {"demo": {"selected": True, "features": ["bad feature"]}},
        {"demo": {"selected": True, "storage_paths": {"data": "relative"}}},
    ]
    for apps in invalid_apps:
        candidate = dict(base)
        candidate["apps"] = apps
        with pytest.raises(ValidationError):
            validate_config(cast(JsonObject, candidate))


def test_json_schema_and_runtime_validation_agree_on_core_rules(tmp_path: Path) -> None:
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "config.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    valid = default_config("chus", tmp_path)
    validator.validate(valid)
    validate_config(valid)

    invalid_cases = (
        _mutated_config(tmp_path, ("schema_version",), 3),
        _mutated_config(tmp_path, ("local_root",), "relative"),
        _mutated_config(tmp_path, ("storage", "mode"), "remote"),
        _mutated_config(tmp_path, ("schedules", "retention"), 0),
    )
    for candidate in invalid_cases:
        assert list(validator.iter_errors(candidate))
        with pytest.raises(ValidationError):
            validate_config(candidate)


def test_config_store_typed_update_and_backup(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"schema_version": 1, "apps": {}}), encoding="utf-8")
    store = ConfigStore(path, "chus", tmp_path)

    settings = store.load_settings()
    assert settings.schema_version == 4
    assert path.with_name("config.json.before-v4").is_file()

    updated = store.update_settings(
        lambda current: current.with_application(
            "demo", ApplicationSettings(True, "1", "", "none", False)
        )
    )
    assert updated.application("demo").selected is True
    assert store.load_settings().application("demo").version == "1"


def test_state_store_repositories_and_unit_of_work(tmp_path: Path) -> None:
    with StateStore(tmp_path / "state.db") as state:
        state.upsert_application(
            "demo",
            version="1.0",
            enabled=True,
            uses_nas=False,
            module_schema=1,
            module_checksum="abc",
            storage_paths={"data": "/srv/demo"},
            image_lock=[{"service": "demo", "reference": "demo:1", "resolved": "demo@sha256:1", "image_id": "id"}],
        )
        typed = state.installed_application("demo")
        assert typed is not None and typed.image_lock[0].service == "demo"
        assert state.application("demo")["enabled"] is True  # type: ignore[index]

        operation_id = state.begin_operation("apply", plan={"preconditions": {"sha": "a"}})
        state.step(operation_id, "demo", "commit", "succeeded", "ok")
        state.finish_operation(operation_id, "partially_succeeded")
        assert state.resumable_operation_record() is not None
        assert state.completed_operation_apps(operation_id) == {"demo"}
        assert state.operation_step_detail(operation_id, "demo", "commit") == "ok"

        state.record_backup("b1", "demo", "filesystem", "/tmp/b1", "1.0", "cold", "succeeded", {"sha": "1"}, True)
        assert state.backup_record("b1").manifest == {"sha": "1"}  # type: ignore[union-attr]
        restore_id = state.begin_restore("demo", "/tmp/b1", "safety")
        state.finish_restore(restore_id, "succeeded")

        assert state.update_nas(True, ["demo"], "montado") is True
        assert state.update_nas(True, ["demo"], "sin cambio") is False
        assert state.nas_record().stopped_apps == ("demo",)

        state.record_backup_repository("/repo", backend="local", repository_id="rid", mountpoint="/mnt", filesystem="ext4")
        assert state.restic_repository_record("/repo").repository_id == "rid"  # type: ignore[union-attr]

        state.set_managed_dns("demo.test", "demo", "192.0.2.1")
        state.set_managed_proxy("demo", "demo.test", 10, None)
        assert state.managed_dns_records()[0].domain == "demo.test"
        assert state.managed_proxy_host_records()[0].remote_id == 10
        dns_snapshot = state.managed_dns()
        proxy_snapshot = state.managed_proxy_hosts()
        state.remove_managed_dns("demo.test")
        state.remove_managed_proxy("demo")
        state.restore_managed_dns(dns_snapshot)
        state.restore_managed_proxy_hosts(proxy_snapshot)
        assert "demo.test" in state.managed_dns()
        assert "demo" in state.managed_proxy_hosts()

        with state.unit_of_work() as uow:
            uow.connection.execute("INSERT INTO metadata(key,value) VALUES('rolled','back')")
        assert state.get_metadata("rolled") == ""

        with state.unit_of_work() as uow:
            uow.connection.execute("INSERT INTO metadata(key,value) VALUES('committed','yes')")
            uow.commit()
        assert state.get_metadata("committed") == "yes"


def test_unit_of_work_state_machine() -> None:
    connection = sqlite3.connect(":memory:")
    uow = UnitOfWork(connection)
    with pytest.raises(RuntimeError, match="no está activa"):
        uow.commit()
    with uow:
        uow.rollback()
    assert connection.in_transaction is False
    connection.close()


def test_external_dtos_validate_complete_and_malicious_data() -> None:
    release = GitHubRelease.from_mapping({"tag_name": "v1", "draft": False, "prerelease": False})
    assert release.to_mapping()["tag_name"] == "v1"
    with pytest.raises(CommandError, match="sin tag"):
        GitHubRelease.from_mapping({})

    host = NpmProxyHost.from_mapping({"id": 7, "domain_names": ["Demo.Test"], "certificate_id": 2})
    assert host.domain_names == ("demo.test",)
    assert NpmCertificate.from_mapping({"id": 2, "domain_names": ["demo.test"]}).certificate_id == 2
    assert NpmDnsProvider.from_mapping({"name": "duckdns"}).name == "duckdns"
    with pytest.raises(CommandError):
        NpmProxyHost.from_mapping({"id": 0, "domain_names": ["demo.test"]})
    with pytest.raises(CommandError):
        NpmProxyHost.from_mapping({"id": 1, "domain_names": "demo.test"})
    with pytest.raises(CommandError):
        NpmCertificate.from_mapping({"id": 1, "domain_names": "demo.test"})
    with pytest.raises(CommandError):
        NpmDnsProvider.from_mapping({})

    image = DockerImageRecord.from_mapping({"reference": "alpine:3", "resolved": "alpine@sha256:x"})
    assert image.to_mapping()["resolved"] == "alpine@sha256:x"
    state = DockerContainerState("id", "demo", "running", "healthy")
    assert state.to_mapping()["health"] == "healthy"
    with pytest.raises(CommandError):
        DockerImageRecord.from_mapping({})

    assert require_object({"ok": True}, context="test") == {"ok": True}
    assert require_object_list([{"ok": True}], context="test") == [{"ok": True}]
    with pytest.raises(CommandError):
        require_object([], context="test")
    with pytest.raises(CommandError):
        require_object_list(["bad"], context="test")


class _Response:
    def __init__(self, value: object = None, *, text: str = "") -> None:
        self.value = value
        self.text = text

    def json(self) -> object:
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value


def test_http_json_boundaries_reject_wrong_shapes() -> None:
    client = object.__new__(HttpClient)
    client.base_url = "https://example.test"
    client.request = lambda *args, **kwargs: _Response({"ok": True})  # type: ignore[method-assign]
    assert client.get_json_object("/x") == {"ok": True}

    client.request = lambda *args, **kwargs: _Response([{"id": 1}])  # type: ignore[method-assign]
    assert client.get_json_objects("/x") == [{"id": 1}]
    with pytest.raises(CommandError, match="objeto JSON"):
        client.get_json_object("/x")

    client.request = lambda *args, **kwargs: _Response(ValueError("bad"))  # type: ignore[method-assign]
    with pytest.raises(CommandError, match="JSON inválida"):
        client.get_json("/x")


def test_github_release_cache_is_validated(tmp_path: Path) -> None:
    client = GitHubReleaseClient(tmp_path)
    cache = tmp_path / "github" / "owner__repo.json"
    cache.write_text(
        json.dumps({"cached_at": "2999-01-01T00:00:00+00:00", "release": {"tag_name": "v2"}}),
        encoding="utf-8",
    )
    assert client.latest_release("owner/repo").tag_name == "v2"

    cache.write_text("not-json", encoding="utf-8")
    assert client._cached_release(cache, 3600) is None


class _FakeHttp:
    def __init__(self) -> None:
        self.responses: dict[str, object] = {}

    def get_json_objects(self, path: str, **kwargs: object) -> list[JsonObject]:
        return cast(list[JsonObject], self.responses[path])

    def request(self, method: str, path: str, **kwargs: object) -> _Response:
        return _Response(self.responses.get(path, {"id": 9}), text="proxy-hosts")

    def close(self) -> None:
        return None


def test_npm_typed_adapters_and_payloads() -> None:
    npm = object.__new__(NpmClient)
    npm.http = _FakeHttp()  # type: ignore[assignment]
    npm.token = "token"
    npm.http.responses["/nginx/proxy-hosts?expand=owner,access_list,certificate"] = [
        {"id": 1, "domain_names": ["demo.test"]}
    ]
    npm.http.responses["/nginx/certificates?expand=owner"] = [
        {"id": 2, "domain_names": ["demo.test"], "provider": "letsencrypt"}
    ]
    npm.http.responses["/nginx/certificates/dns-providers"] = [{"id": "duckdns", "name": "DuckDNS"}]

    assert npm.proxy_hosts()[0].remote_id == 1
    assert npm.certificates()[0].certificate_id == 2
    assert npm.providers()[0].provider_id == "duckdns"
    assert npm.list_proxy_hosts()[0]["id"] == 1
    assert npm.list_certificates()[0]["provider"] == "letsencrypt"
    assert npm.dns_providers()[0]["id"] == "duckdns"

    request = ProxyHostRequest("demo.test", "demo", 8080, websocket=True, certificate_id=2)
    payload = npm.payload(request)
    assert payload["ssl_forced"] is True
    assert payload["allow_websocket_upgrade"] is True
    assert npm.create_proxy_host(request)["id"] == 9
    assert npm.update_proxy_host(9, request)["id"] == 9

    restored = npm.payload_from_host({"domain_names": ["demo.test"], "enabled": True, "ignored": "secret"})
    assert restored == {"domain_names": ["demo.test"], "enabled": True}
    with pytest.raises(CommandError, match="sin dominio"):
        npm.payload_from_host({"domain_names": []})


def test_saved_plan_boundary_reports_input_and_schema_errors(tmp_path: Path) -> None:
    schema = Path(__file__).resolve().parents[2] / "schemas" / "plan.schema.json"
    plan_file = tmp_path / "plan.json"

    plan_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValidationError, match="No se puede leer"):
        load_saved_plan(plan_file, schema)

    plan_file.write_text("[]", encoding="utf-8")
    with pytest.raises(ValidationError, match="objeto JSON"):
        load_saved_plan(plan_file, schema)

    plan_file.write_text("{}", encoding="utf-8")
    with pytest.raises(ValidationError, match="Plan guardado inválido"):
        load_saved_plan(plan_file, schema)
    with pytest.raises(ValidationError, match="No se puede validar"):
        load_saved_plan(plan_file, tmp_path / "missing.schema.json")

    empty_plan = {
        "schema_version": 1,
        "plan_id": "plan-empty",
        "generated_at": "2026-07-25T00:00:00Z",
        "warnings": [],
        "preconditions": {
            "config_sha256": "0" * 64,
            "lock_sha256": "0" * 64,
            "catalog_sha256": "0" * 64,
            "state_sha256": "0" * 64,
        },
        "applications": [],
    }
    plan_file.write_text(json.dumps(empty_plan), encoding="utf-8")
    with pytest.raises(ValidationError, match="no contiene aplicaciones"):
        load_saved_plan(plan_file, schema)


def test_path_boundaries_reject_symlinks_and_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(target, target_is_directory=True)
    with pytest.raises(ConfigurationError, match="enlace simbólico"):
        ensure_not_symlink(linked)
    with pytest.raises(ConfigurationError, match="escapa"):
        managed_child(tmp_path.parent / "outside", tmp_path)

    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setenv("USER", "missing-user")
    monkeypatch.delenv("SUDO_USER", raising=False)
    account = SimpleNamespace(pw_name="real-user", pw_dir=str(tmp_path / "real-home"))
    monkeypatch.setattr("homelab.paths.pwd.getpwuid", lambda _uid: account)

    def missing_account(_user: str) -> object:
        raise KeyError("missing")

    monkeypatch.setattr("homelab.paths.pwd.getpwnam", missing_account)
    assert calling_user() == ("real-user", tmp_path / "real-home")


def test_historical_rollback_preserves_primary_and_compensation_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary = RuntimeError("deploy failed")
    compensation = RuntimeError("config restore failed")
    calls: list[tuple[str, str]] = []

    class FailingExecutor:
        def ensure_runtime(self) -> None:
            return None

        def apply_one(self, _operation_id: str, _item: ApplicationPlan) -> None:
            raise primary

    installed = InstalledApplication(
        app_id="demo",
        version="2.0",
        enabled=True,
        uses_nas=False,
        module_schema=1,
        module_checksum="checksum",
        storage_paths={},
        image_lock=(),
        installed_at=None,
        updated_at=None,
    )
    service = OperationCoordinator(
        catalog=cast(Any, object()),
        state=cast(
            Any,
            SimpleNamespace(installed_application=lambda _app_id: installed),
        ),
        version_lock=cast(Any, object()),
        config_store=cast(Any, object()),
        config_provider=lambda: {"apps": {"demo": {"version": "2.0"}}},
        storage_provider=cast(Any, lambda: object()),
        executor_factory=lambda: cast(Any, FailingExecutor()),
        restore_provider=cast(Any, lambda: object()),
        reload_runtime=lambda: None,
    )

    def set_version(app_id: str, version: str) -> None:
        calls.append((app_id, version))
        if len(calls) == 2:
            raise compensation

    monkeypatch.setattr(service, "_set_desired_version", set_version)
    item = ApplicationPlan(
        app_id="demo",
        name="Demo",
        action="upgrade",
        current_version="1.0",
        target_version="2.0",
        dependencies=(),
        storage=(),
        domain=None,
    )
    backup = BackupRecord(
        backup_id="backup-1",
        app_id="demo",
        backend="filesystem",
        path="/backup",
        version="1.0",
        consistency="application",
        status="succeeded",
        created_at="2026-01-01T00:00:00+00:00",
        verified_at=None,
        manifest={},
    )
    with pytest.raises(RollbackError) as captured:
        service._rollback_version("op-rollback", item, backup)
    assert captured.value.primary_error is primary
    assert captured.value.rollback_error is compensation
    assert calls == [("demo", "1.0"), ("demo", "2.0")]
