from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.catalog import Catalog
from homelab.config import default_config
from homelab.errors import ErrorCode, HomelabError, ValidationError
from homelab.models.configuration import settings_from_json, settings_to_json
from homelab.models.operation import OperationRecord
from homelab.models.plan import ApplicationPlan, DomainChange, ExecutionPlan, PlanPreconditions
from homelab.models.state import BackupRecord, InstalledApplication, NasState
from homelab.use_cases.apply import ApplyRequest, ApplyResult, ApplyUseCase
from homelab.use_cases.catalog import CatalogUseCase
from homelab.use_cases.configuration import ConfigurationUseCase, NetworkDetection
from homelab.use_cases.doctor import DoctorRequest, DoctorUseCase
from homelab.use_cases.domains import DomainsUseCase
from homelab.use_cases.lifecycle import LifecycleUseCase
from homelab.use_cases.operations import OperationsRequest, OperationsUseCase
from homelab.use_cases.plan import PlanRequest, PlanUseCase, load_saved_plan
from homelab.use_cases.status import ServiceState, StatusUseCase

ROOT = Path(__file__).resolve().parents[2]


def settings(tmp_path: Path):
    raw = default_config("tester", tmp_path)
    catalog = Catalog(ROOT / "apps").load()
    raw["apps"] = {
        app_id: {
            "selected": app_id == "nginx-proxy-manager",
            "version": module.versions.recommended,
            "domain": "",
            "access": "none",
            "uses_nas": False,
            "storage_paths": {},
            "features": [],
        }
        for app_id, module in catalog.active().items()
    }
    return settings_from_json(raw), catalog


def installed(app_id: str = "app", **overrides):
    values = dict(
        app_id=app_id,
        version="1.0",
        enabled=True,
        uses_nas=False,
        module_schema=1,
        module_checksum="sum",
        storage_paths={},
        image_lock=(),
        installed_at="2026-01-01T00:00:00+00:00",
        updated_at=None,
    )
    values.update(overrides)
    return InstalledApplication(**values)


@contextmanager
def maintenance(_seconds):
    yield object()


def test_dynamic_model_decoders_and_fallbacks() -> None:
    assert InstalledApplication.from_mapping({"storage_json": {}, "image_lock_json": []}).storage_paths == {}
    assert InstalledApplication.from_mapping({"storage_json": "", "image_lock_json": ""}).image_lock == ()
    assert InstalledApplication.from_mapping({"storage_json": "not-json", "image_lock_json": "not-json"}).storage_paths == {}
    assert InstalledApplication.from_mapping({"storage_json": "[]", "image_lock_json": "{}"}).image_lock == ()
    assert BackupRecord.from_mapping({"manifest_json": {"ok": True}}).manifest == {"ok": True}
    assert NasState.from_mapping({"stopped_apps": ["a"]}).stopped_apps == ("a",)
    assert NasState.from_mapping({"stopped_apps_json": None}).stopped_apps == ()
    assert NasState.from_mapping({"stopped_apps_json": "bad"}).stopped_apps == ()

    direct = {"x": 1}
    record = OperationRecord.from_mapping({"plan_json": direct, "preconditions_json": "not-json"})
    assert record.plan == direct and record.preconditions is None
    record = OperationRecord.from_mapping({"plan_json": "[]", "preconditions_json": "{}"})
    assert record.plan is None and record.preconditions == {}

    assert DomainChange.from_mapping({"access": "invalid"}).access == "none"
    assert ApplicationPlan.from_mapping({"action": "invalid"}).action == "unchanged"


def test_configuration_text_validation_and_empty_migrations(tmp_path: Path) -> None:
    typed, _ = settings(tmp_path)
    data = settings_to_json(typed)
    data["admin"]["user"] = 12
    with pytest.raises(ValidationError):
        settings_from_json(data)
    data = settings_to_json(typed)
    data["migration"] = {}
    assert settings_to_json(settings_from_json(data)).get("migration", {}) == {}


def test_homelab_error_secondary_errors() -> None:
    error = HomelabError(
        "principal",
        code=ErrorCode.INTERNAL_ERROR,
        secondary_errors=("rollback 1", "rollback 2"),
    )
    assert error.to_mapping()["secondary_errors"] == ["rollback 1", "rollback 2"]


def test_small_use_case_branches(tmp_path: Path) -> None:
    assert ApplyResult(None, False).has_pending_work is False
    calls: list[str] = []
    coordinator = SimpleNamespace(resume=lambda value: f"resume-{value}")
    executor = SimpleNamespace(execute=lambda plan: "new-op")
    use = ApplyUseCase(
        coordinator=coordinator,
        executor_factory=lambda: executor,
        maintenance=maintenance,
        reload_runtime=lambda: calls.append("reload"),
        post_apply=lambda: calls.append("post"),
    )
    resumed = use.execute(ApplyRequest(resume_operation_id="old"))
    assert resumed.has_pending_work and resumed.resumed
    plan = ExecutionPlan((), "now")
    created = use.execute(ApplyRequest(plan=plan))
    assert created.operation_id == "new-op" and calls == ["reload", "post"]
    with pytest.raises(ValueError):
        use.execute(ApplyRequest())

    findings = [SimpleNamespace(level="error"), SimpleNamespace(level="warning"), SimpleNamespace(level="info")]
    doctor = SimpleNamespace(run=lambda *, preflight: (3 if preflight else 0, findings))
    result = DoctorUseCase(lambda: doctor).execute(DoctorRequest(preflight=True))
    assert result.exit_code == 3 and result.errors == 1 and result.warnings == 1

    applied: list[bool] = []
    manager = SimpleNamespace(apply=lambda: applied.append(True))
    assert not DomainsUseCase(lambda: manager, maintenance, lambda: False).execute().applied
    assert DomainsUseCase(lambda: manager, maintenance, lambda: True).execute().applied
    assert applied == [True]


def test_catalog_configuration_and_lifecycle_edge_paths(tmp_path: Path) -> None:
    typed, catalog = settings(tmp_path)
    catalog_use = CatalogUseCase(catalog)
    app_id = next(iter(catalog.active()))
    module = catalog.get(app_id)
    optional = tuple(module.security.optional_features)
    if optional:
        with_feature = catalog_use.set_feature(typed, app_id=app_id, feature=optional[0], enabled=True)
        without = catalog_use.set_feature(with_feature, app_id=app_id, feature=optional[0], enabled=False)
        assert optional[0] not in without.application(app_id).features
    else:
        with pytest.raises(ValidationError):
            catalog_use.set_feature(typed, app_id=app_id, feature="missing", enabled=False)
    assert catalog_use.set_selected(typed, app_ids=(app_id,), selected=False).settings.application(app_id).selected is False

    config = ConfigurationUseCase(catalog)
    assert config.set_network(typed, NetworkDetection()) is typed
    updated = config.set_network(typed, NetworkDetection(server_ip="192.0.2.2", lan_subnet=""))
    assert updated.network.server_ip == "192.0.2.2"
    with pytest.raises(ValidationError):
        config.set_json_path(typed, path=(), value=True)
    with pytest.raises(ValidationError):
        config.set_json_path(typed, path=("admin", "user", "nested"), value=True)
    created = config.set_json_path(typed, path=("migration", "imported_from"), value=1)
    assert settings_to_json(created)["migration"]["imported_from"] == 1

    selected = next(iter(catalog_use.selected_ids(typed)))
    state = SimpleNamespace(
        installed_application=lambda app: None,
        installed_applications=lambda: (installed(selected, enabled=False), installed("unknown")),
    )
    executor = SimpleNamespace(ensure_runtime=lambda: None, pull=lambda *_: None, start=lambda *_: None, stop=lambda *_: None)
    life = LifecycleUseCase(
        catalog=catalog,
        settings_provider=lambda: typed,
        config_provider=lambda: settings_to_json(typed),
        state=state,
        executor_factory=lambda: executor,
        version_selector=SimpleNamespace(selected=lambda *_: "1"),
        storage=SimpleNamespace(nas_status=lambda: SimpleNamespace(available=False)),
        backup=SimpleNamespace(initialize_backend=lambda: {"ok": True}, create=lambda app: {"app": app}),
        restore=SimpleNamespace(restore=lambda *_args, **_kwargs: None),
        maintenance=maintenance,
    )
    assert life.start().started == ()
    assert life.stop() == ()
    assert life.backup_apps(initialize=True).initialized == {"ok": True}
    assert life.backup_apps(app_id="explicit").backups == (("explicit", {"app": "explicit"}),)


def test_operations_plan_and_status_exception_paths(tmp_path: Path) -> None:
    state = SimpleNamespace(
        operations=lambda **_kw: [],
        operation=lambda _op: None,
        operation_steps=lambda _op: [],
    )
    coordinator = SimpleNamespace(resume=lambda value: value, rollback=lambda value: value)
    use = OperationsUseCase(state=state, coordinator=coordinator, maintenance=maintenance, reload_runtime=lambda: None)
    with pytest.raises(ValidationError):
        use.execute(OperationsRequest(action="show", operation_id="missing"))
    with pytest.raises(ValidationError):
        use.execute(OperationsRequest(action="invalid"))  # type: ignore[arg-type]

    planner = SimpleNamespace(build=lambda: ExecutionPlan((), "now"), as_dict=lambda plan: plan.as_dict())
    target = tmp_path / "plan.json"
    assert PlanUseCase(planner).execute(PlanRequest(target)).saved_to == target
    bad_schema = tmp_path / "bad-schema.json"
    bad_schema.write_text("not-json")
    target.write_text("{}")
    with pytest.raises(ValidationError, match="validar"):
        load_saved_plan(target, bad_schema)

    typed, _ = settings(tmp_path)
    app = installed(last_backup="2026-01-10T00:00:00")
    status_state = SimpleNamespace(
        nas_record=lambda: (_ for _ in ()).throw(RuntimeError("nas")),
        installed_applications=lambda: (app,),
        operations=lambda **_kw: [],
    )
    docker = SimpleNamespace(
        info_ok=lambda: True,
        project_running=lambda _path: (_ for _ in ()).throw(ValueError("state")),
        container_state_models=lambda _path: [],
    )
    catalog = SimpleNamespace(get=lambda _app: (_ for _ in ()).throw(KeyError("missing")))
    status = StatusUseCase(
        settings=typed,
        state=status_state,
        docker=docker,
        catalog=catalog,
        apps_root=tmp_path,
        validate_configuration=lambda: None,
        runtime_status=lambda: (_ for _ in ()).throw(RuntimeError("runtime")),
        now=lambda: datetime(2026, 1, 11, tzinfo=timezone.utc),
    ).execute(operation_limit=100)
    assert status.applications[0].state is ServiceState.ERROR
    assert status.applications[0].health == "error"
    assert status.last_backup == "2026-01-10T00:00:00"
    assert len(status.warnings) == 3
