from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from homelab.atomic import atomic_write_bytes, atomic_write_json, atomic_write_secret, atomic_write_text
from homelab.catalog import Catalog
from homelab.config import default_config
from homelab.context import AppContext
from homelab.db import StateStore
from homelab.db.unit_of_work import TransactionManager, UnitOfWork
from homelab.errors import ConfigurationError, ValidationError
from homelab.models import InstalledApplication
from homelab.models.configuration import HomelabSettings, settings_from_json
from homelab.runtime import Runtime
from homelab.types import JsonObject
from homelab.ui import Ui
from homelab.use_cases.catalog import CatalogUseCase
from homelab.use_cases.configuration import ConfigurationUseCase, NetworkDetection, parse_network
from homelab.use_cases.lifecycle import LifecycleUseCase

ROOT = Path(__file__).resolve().parents[2]


def _settings(tmp_path: Path) -> HomelabSettings:
    raw = default_config("tester", tmp_path)
    raw["apps"] = {
        app_id: {
            "selected": app_id == "immich",
            "version": module.versions.recommended,
            "domain": "",
            "access": "none",
            "uses_nas": app_id == "immich",
            "storage_paths": {},
            "features": [],
        }
        for app_id, module in Catalog(ROOT / "apps").load().active().items()
    }
    return settings_from_json(raw)


def test_nested_repository_writes_are_rolled_back_atomically(tmp_path: Path) -> None:
    with StateStore(tmp_path / "state.db") as state:
        with pytest.raises(RuntimeError, match="fallo"):
            with state.unit_of_work():
                state.set_managed_dns("demo.test", "demo", "192.0.2.10")
                state.set_metadata("phase", "written")
                raise RuntimeError("fallo")

        assert state.managed_dns() == {}
        assert state.get_metadata("phase") == ""

        with state.unit_of_work() as uow:
            state.set_managed_dns("demo.test", "demo", "192.0.2.10")
            state.set_metadata("phase", "written")
            uow.commit()

        assert state.managed_dns()["demo.test"]["address"] == "192.0.2.10"
        assert state.get_metadata("phase") == "written"


def test_unit_of_work_savepoint_isolated_rollback_and_lifo() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE values_table(value TEXT)")
    manager = TransactionManager.for_connection(connection)
    try:
        with UnitOfWork(manager) as outer:
            connection.execute("INSERT INTO values_table VALUES('outer')")
            with UnitOfWork(manager) as inner:
                connection.execute("INSERT INTO values_table VALUES('inner')")
                inner.rollback()
            outer.commit()
        assert connection.execute("SELECT value FROM values_table").fetchall() == [("outer",)]

        first = UnitOfWork(manager)
        second = UnitOfWork(manager)
        first.__enter__()
        second.__enter__()
        with pytest.raises(RuntimeError, match="LIFO"):
            first.commit()
        second.rollback()
        first.rollback()

        with pytest.raises(RuntimeError, match="no está activa"):
            first.commit()
        first.__enter__()
        with pytest.raises(RuntimeError, match="ya está activa"):
            first.__enter__()
        first.rollback()

        # Una misma instancia puede reutilizarse sin conservar un commit anterior.
        reusable = UnitOfWork(manager)
        with reusable:
            connection.execute("INSERT INTO values_table VALUES('committed')")
            reusable.commit()
        with reusable:
            connection.execute("INSERT INTO values_table VALUES('rolled-back')")
        assert connection.execute("SELECT value FROM values_table ORDER BY rowid").fetchall() == [
            ("outer",),
            ("committed",),
        ]

        # Si existe una transacción externa, la UoW usa un savepoint y no la confirma.
        connection.execute("BEGIN")
        connection.execute("INSERT INTO values_table VALUES('external')")
        with UnitOfWork(manager) as nested:
            connection.execute("INSERT INTO values_table VALUES('savepoint')")
            nested.commit()
        assert connection.in_transaction
        connection.rollback()
        assert connection.execute("SELECT value FROM values_table ORDER BY rowid").fetchall() == [
            ("outer",),
            ("committed",),
        ]
    finally:
        TransactionManager.release(connection)
        connection.close()


def test_catalog_use_case_centralizes_dependencies_features_and_versions(tmp_path: Path) -> None:
    catalog = Catalog(ROOT / "apps").load()
    use_case = CatalogUseCase(catalog)
    settings = _settings(tmp_path)

    result = use_case.set_selected(settings, app_ids=("immich",), selected=True)
    assert "immich" in result.selected_ids
    for dependency in catalog.closure(("immich",)):
        assert result.settings.application(dependency).selected

    changed = use_case.set_version(result.settings, app_id="immich", version=" 2.1 ")
    assert changed.application("immich").version == "2.1"
    with pytest.raises(ValidationError, match="no puede quedar vacía"):
        use_case.set_version(changed, app_id="immich", version=" ")
    with pytest.raises(ValidationError, match="función no soportada"):
        use_case.set_feature(changed, app_id="immich", feature="missing", enabled=True)

    indexed = use_case.select_indexes(settings, indexes={1})
    assert indexed.selected_ids


def test_configuration_use_case_produces_valid_immutable_settings(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    use_case = ConfigurationUseCase(Catalog(ROOT / "apps").load())

    settings = use_case.set_admin(settings, user="admin", email="admin@example.test")
    settings = use_case.set_network(
        settings,
        NetworkDetection("192.0.2.10", "eth0", "192.0.2.0/24"),
    )
    settings = use_case.set_duckdns(settings, base_domain="example.duckdns.org")
    settings = use_case.set_backup(
        settings,
        backend="restic",
        repository="/srv/restic",
        password_file="/run/secrets/restic",
    )
    settings = use_case.set_application_domain(
        settings,
        app_id="immich",
        domain="immich.example.test",
        access="lan",
    )
    settings = use_case.set_json_path(settings, path=("timezone",), value="Europe/Madrid")

    assert settings.admin.email == "admin@example.test"
    assert settings.network.lan_subnet == "192.0.2.0/24"
    assert settings.duckdns.enabled
    assert settings.backup.backend == "restic"
    assert settings.application("immich").domain == "immich.example.test"

    unchanged = use_case.set_network(settings, NetworkDetection())
    assert unchanged is settings
    with pytest.raises(ValidationError, match="Backend"):
        use_case.set_backup(settings, backend="invalid", repository="", password_file="")
    with pytest.raises(ValidationError, match="no puede quedar vacía"):
        use_case.set_json_path(settings, path=(), value=True)
    with pytest.raises(ValidationError, match="no es un objeto"):
        use_case.set_json_path(settings, path=("timezone", "value"), value=True)


def test_network_parser_handles_valid_invalid_and_partial_output() -> None:
    detected = parse_network(
        "default via 192.0.2.1 dev enp3s0 src 192.0.2.20 metric 100",
        "2: enp3s0 inet invalid inet 192.0.2.20/24 brd 192.0.2.255",
    )
    assert detected == NetworkDetection("192.0.2.20", "enp3s0", "192.0.2.0/24")
    assert parse_network("") == NetworkDetection()


class _Executor:
    def __init__(self) -> None:
        self.runtime_checks = 0
        self.pulled: list[tuple[str, str]] = []
        self.started: list[str] = []
        self.stopped: list[str] = []

    def ensure_runtime(self) -> None:
        self.runtime_checks += 1

    def pull(self, app_id: str, version: str) -> None:
        self.pulled.append((app_id, version))

    def start(self, app_id: str) -> None:
        self.started.append(app_id)

    def stop(self, app_id: str) -> None:
        self.stopped.append(app_id)


class _State:
    def __init__(self, values: dict[str, InstalledApplication]) -> None:
        self.values = values

    def installed_application(self, app_id: str) -> InstalledApplication | None:
        return self.values.get(app_id)

    def installed_applications(self) -> tuple[InstalledApplication, ...]:
        return tuple(self.values.values())


class _Backup:
    def __init__(self) -> None:
        self.created: list[str] = []

    def initialize_backend(self) -> JsonObject:
        return {"repository": "/repo", "repository_id": "id"}

    def create(self, app_id: str) -> JsonObject:
        self.created.append(app_id)
        return {"path": f"/backup/{app_id}"}


class _Restore:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, bool]] = []

    def restore(self, app_id: str, source: str, *, verify_only: bool = False) -> None:
        self.calls.append((app_id, source, verify_only))


class _Versions:
    def selected(self, app_id: str, _catalog: Catalog, _config: JsonObject) -> str:
        return f"version-{app_id}"


class _Maintenance:
    def __init__(self) -> None:
        self.timeouts: list[float] = []

    @contextmanager
    def __call__(self, timeout: float):
        self.timeouts.append(timeout)
        yield


def test_lifecycle_use_case_covers_pull_start_stop_backup_restore(tmp_path: Path) -> None:
    catalog = Catalog(ROOT / "apps").load()
    settings = _settings(tmp_path)
    selected = CatalogUseCase(catalog).selected_ids(settings)
    installed = {
        app_id: InstalledApplication(
            app_id=app_id,
            version="1",
            enabled=True,
            uses_nas=app_id == "immich",
            module_schema=2,
            module_checksum="checksum",
            storage_paths={},
            image_lock=(),
            installed_at="now",
            updated_at="now",
        )
        for app_id in selected
    }
    executor = _Executor()
    backup = _Backup()
    restore = _Restore()
    maintenance = _Maintenance()
    storage = SimpleNamespace(nas_status=lambda: SimpleNamespace(available=False))
    use_case = LifecycleUseCase(
        catalog=catalog,
        settings_provider=lambda: settings,
        config_provider=lambda: settings.to_mapping(),
        state=_State(installed),
        executor_factory=lambda: executor,
        version_selector=_Versions(),
        storage=storage,
        backup=backup,
        restore=restore,
        maintenance=maintenance,
    )

    assert use_case.pull() == selected
    assert executor.runtime_checks == 1
    assert [app for app, _ in executor.pulled] == list(selected)

    nas_settings = HomelabSettings.from_mapping(
        {**settings.to_mapping(), "storage": {**settings.storage.to_mapping(), "active_backend": "nas"}}
    )
    use_case.settings_provider = lambda: nas_settings
    start = use_case.start()
    assert "immich" in start.skipped_nas
    assert "immich" not in start.started

    stopped = use_case.stop()
    assert tuple(executor.stopped) == stopped

    initialized = use_case.backup_apps(initialize=True)
    assert initialized.initialized == {"repository": "/repo", "repository_id": "id"}
    one = use_case.backup_apps("immich")
    assert one.backups[0][0] == "immich"
    use_case.restore("immich", "/backup/source", verify_only=True)
    assert restore.calls == [("immich", "/backup/source", True)]
    assert maintenance.timeouts == [600, 86400, 86400]


def test_atomic_writes_replace_content_preserve_mode_and_reject_symlink(tmp_path: Path) -> None:
    target = tmp_path / "config.json"
    atomic_write_json(target, {"a": 1}, mode=0o640)
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert target.stat().st_mode & 0o777 == 0o640

    atomic_write_text(target, "nuevo\n", mode=0o600)
    assert target.read_text(encoding="utf-8") == "nuevo\n"
    assert target.stat().st_mode & 0o777 == 0o600

    atomic_write_bytes(target, b"bytes", mode=0o600)
    assert target.read_bytes() == b"bytes"

    atomic_write_secret(target, "secreto")
    assert target.read_text(encoding="utf-8") == "secreto"
    assert target.stat().st_mode & 0o777 == 0o600

    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(ConfigurationError, match="enlace simbólico"):
        atomic_write_text(link, "rechazado")


def test_runtime_configuration_is_copy_only_and_services_are_lazy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USER", "root")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("HOMELAB_CREDENTIALS_FILE", str(home / "credentials.txt"))
    runtime = Runtime(AppContext.build(ROOT), Ui(json_output=False))
    try:
        assert "state" not in runtime.__dict__
        assert "_services" not in runtime.__dict__
        copied = runtime.config
        cast(dict[str, object], copied["network"])["proxy_name"] = "mutated"
        assert runtime.settings.network.proxy_name != "mutated"
        assert runtime.config["network"]["proxy_name"] != "mutated"  # type: ignore[index]
        _ = runtime.catalog
        assert "state" not in runtime.__dict__
    finally:
        runtime.close()
