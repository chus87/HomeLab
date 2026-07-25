from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from homelab.cli_parser import build_parser
from homelab.commands.common import source_root
from homelab.commands.lifecycle import _load_saved_plan
from homelab.config import default_config
from homelab.context import AppContext
from homelab.db import StateStore
from homelab.errors import ConflictError
from homelab.models import ApplicationPlan, ExecutionPlan, HomelabSettings
from homelab.operations.apply import ApplicationExecutor
from homelab.operations.history import OperationCoordinator
from homelab.planning import Planner
from homelab.runtime import Runtime
from homelab.ui import Ui

ROOT = Path(__file__).resolve().parents[2]


def prepare_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppContext:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USER", "root")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("HOMELAB_CREDENTIALS_FILE", str(home / "credentials.txt"))
    return AppContext.build(ROOT)


def configured_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Runtime:
    context = prepare_context(tmp_path, monkeypatch)
    runtime = Runtime(context, Ui(json_output=False))

    def mutate(data: dict[str, Any]) -> dict[str, Any]:
        data["local_root"] = str(tmp_path / "dockers")
        data["admin"] = {"user": "admin", "email": "admin@example.test"}
        data["storage"]["mode"] = "local"
        data["storage"]["active_backend"] = "local"
        data["storage"]["pinned"] = True
        data["storage"]["backup_root"] = str(tmp_path / "backups")
        return data

    runtime.config_store.update(mutate)
    runtime.reload()
    return runtime


def test_cli_is_thin_and_commands_are_split() -> None:
    cli_lines = (ROOT / "src/homelab/cli.py").read_text(encoding="utf-8").splitlines()
    assert len(cli_lines) < 180
    for module in ("catalog", "common", "configuration", "development", "interactive", "lifecycle"):
        assert (ROOT / "src/homelab/commands" / f"{module}.py").is_file()
    assert (ROOT / "src/homelab/runtime.py").is_file()


def test_source_root_is_correct_after_moving_common_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOMELAB_ROOT", raising=False)
    assert source_root() == ROOT


def test_runtime_reload_rebuilds_config_dependent_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        previous_storage = runtime.storage
        previous_backup = runtime.backup

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            data["network"]["proxy_name"] = "proxy-reloaded"
            return data

        runtime.config_store.update(mutate)
        runtime.reload()
        assert runtime.config["network"]["proxy_name"] == "proxy-reloaded"
        assert runtime.storage is not previous_storage
        assert runtime.backup is not previous_backup
        assert runtime.storage.config == runtime.config
        assert runtime.storage.config is not runtime.config
        assert runtime.backup.config == runtime.config
        assert runtime.backup.config is not runtime.config
    finally:
        runtime.close()


def test_typed_configuration_boundary() -> None:
    raw = default_config("tester", Path("/home/tester"))
    raw["apps"] = {
        "demo": {
            "selected": True,
            "version": "1.2.3",
            "domain": "demo.example.test",
            "access": "lan",
            "uses_nas": True,
            "storage_paths": {"data": "/srv/demo"},
            "features": ["usb", "usb"],
        }
    }
    settings = HomelabSettings.from_mapping(raw)
    app = settings.application("demo")
    assert app.selected
    assert app.access == "lan"
    assert app.features == ("usb",)
    assert app.storage_paths["data"] == "/srv/demo"


def test_plan_roundtrip_keeps_preconditions_and_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        runtime.config_store.update(
            lambda data: (data["apps"]["omnitools"].update({"selected": True}) or data)
        )
        runtime.reload()
        plan = Planner(
            runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage
        ).build()
        restored = ExecutionPlan.from_mapping(plan.as_dict())
        assert restored.plan_id == plan.plan_id
        assert restored.preconditions == plan.preconditions
        assert restored.applications[0].input_sha256
        assert restored.applications[0].desired_checksum
        assert restored.as_dict() == plan.as_dict()
    finally:
        runtime.close()


def test_saved_plan_reader_rejects_plan_without_preconditions(tmp_path: Path) -> None:
    target = tmp_path / "plan.json"
    target.write_text(json.dumps({"applications": [{"id": "demo"}]}), encoding="utf-8")
    with pytest.raises(Exception, match="inválido"):
        _load_saved_plan(str(target))


def test_executor_rejects_obsolete_plan_before_using_docker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        runtime.config_store.update(
            lambda data: (data["apps"]["omnitools"].update({"selected": True}) or data)
        )
        runtime.reload()
        plan = Planner(
            runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage
        ).build()
        runtime.config_store.update(
            lambda data: (data["network"].update({"proxy_name": "changed"}) or data)
        )
        runtime.reload()
        executor = ApplicationExecutor(
            runtime.context,
            runtime.config_store,
            runtime.config,
            runtime.catalog,
            runtime.state,
            runtime.version_lock,
            runtime.runner,
            runtime.docker,
            runtime.storage,
            runtime.hooks,
            runtime.health,
            runtime.backup,
        )
        with pytest.raises(ConflictError, match="obsoleto"):
            executor._validate_plan(plan)
    finally:
        runtime.close()


def test_operation_history_persists_plan_links_and_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = prepare_context(tmp_path, monkeypatch)
    context.paths.prepare()
    plan = ExecutionPlan(
        applications=(),
        generated_at="2026-07-25T10:00:00+02:00",
        plan_id="plan-test",
    ).as_dict()
    with StateStore(context.paths.state_db) as state:
        parent = state.begin_operation("apply", plan=plan)
        state.step(parent, "demo", "commit", "succeeded", "done")
        state.finish_operation(parent, "partially_succeeded")
        child = state.begin_operation("apply", plan=plan, parent_operation_id=parent, retry_of=parent)
        state.finish_operation(child, "succeeded")

        record = state.operation(child)
        assert record is not None
        assert record.parent_operation_id == parent
        assert record.retry_of == parent
        assert record.plan and record.plan["plan_id"] == "plan-test"
        assert state.completed_operation_apps(parent) == {"demo"}
        assert state.operation_steps(parent)[0].detail == "done"
        assert [item.operation_id for item in state.operations(limit=2)] == [child, parent]


class FakeExecutor:
    def __init__(self) -> None:
        self.executed: list[tuple[ExecutionPlan, str | None, str | None]] = []
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.runtime_checks = 0

    def ensure_runtime(self) -> None:
        self.runtime_checks += 1

    def execute(
        self,
        plan: ExecutionPlan,
        *,
        parent_operation_id: str | None = None,
        retry_of: str | None = None,
    ) -> str:
        self.executed.append((plan, parent_operation_id, retry_of))
        return "op-resumed"

    def start(self, app_id: str) -> None:
        self.started.append(app_id)

    def stop(self, app_id: str) -> None:
        self.stopped.append(app_id)


class FakeRestore:
    def restore(self, _app_id: str, _source: str) -> None:
        pass


def coordinator(runtime: Runtime, fake: FakeExecutor) -> OperationCoordinator:
    return OperationCoordinator(
        catalog=runtime.catalog,
        state=runtime.state,
        version_lock=runtime.version_lock,
        config_store=runtime.config_store,
        config_provider=lambda: runtime.config,
        storage_provider=lambda: runtime.storage,
        executor_factory=lambda: fake,  # type: ignore[arg-type]
        restore_provider=lambda: FakeRestore(),  # type: ignore[arg-type]
        reload_runtime=runtime.reload,
    )


def test_resume_uses_persisted_plan_and_links_new_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    fake = FakeExecutor()
    try:
        runtime.config_store.update(
            lambda data: (data["apps"]["omnitools"].update({"selected": True}) or data)
        )
        runtime.reload()
        plan = Planner(
            runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage
        ).build()
        original = runtime.state.begin_operation("apply", plan=plan.as_dict())
        runtime.state.finish_operation(original, "failed")

        result = coordinator(runtime, fake).resume(original)
        assert result == "op-resumed"
        resumed, parent, retry = fake.executed[0]
        assert parent == original
        assert retry == original
        assert resumed.applications == plan.applications
        assert resumed.preconditions is not None
    finally:
        runtime.close()


def test_resume_rejects_changed_pending_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    fake = FakeExecutor()
    try:
        runtime.config_store.update(
            lambda data: (data["apps"]["omnitools"].update({"selected": True}) or data)
        )
        runtime.reload()
        plan = Planner(
            runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage
        ).build()
        original = runtime.state.begin_operation("apply", plan=plan.as_dict())
        runtime.state.finish_operation(original, "failed")
        runtime.config_store.update(
            lambda data: (data["apps"]["omnitools"].update({"domain": "new.example.test"}) or data)
        )
        runtime.reload()

        with pytest.raises(ConflictError, match="intención"):
            coordinator(runtime, fake).resume(original)
        assert not fake.executed
    finally:
        runtime.close()


def test_historical_rollback_reverses_completed_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    fake = FakeExecutor()
    try:
        item = ApplicationPlan(
            app_id="omnitools",
            name="OmniTools",
            action="stop",
            current_version="1.0",
            target_version="1.0",
            dependencies=(),
            storage=(),
            domain=None,
        )
        plan = ExecutionPlan((item,), "now", plan_id="plan-stop")
        original = runtime.state.begin_operation("apply", plan=plan.as_dict())
        runtime.state.step(original, "omnitools", "stop", "succeeded")
        runtime.state.finish_operation(original, "succeeded")

        rollback_id = coordinator(runtime, fake).rollback(original)
        assert rollback_id.startswith("op-")
        assert fake.started == ["omnitools"]
        assert fake.runtime_checks == 1
        assert runtime.state.operation(original).status == "rolled_back"  # type: ignore[union-attr]
    finally:
        runtime.close()


def test_historical_rollback_rejects_install_without_side_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    fake = FakeExecutor()
    try:
        item = ApplicationPlan(
            app_id="omnitools",
            name="OmniTools",
            action="install",
            current_version=None,
            target_version="1.0",
            dependencies=(),
            storage=(),
            domain=None,
        )
        plan = ExecutionPlan((item,), "now", plan_id="plan-install")
        original = runtime.state.begin_operation("apply", plan=plan.as_dict())
        runtime.state.step(original, "omnitools", "commit", "succeeded")
        runtime.state.finish_operation(original, "succeeded")

        with pytest.raises(ConflictError, match="no seguro"):
            coordinator(runtime, fake).rollback(original)
        assert not fake.started and not fake.stopped
        assert runtime.state.operation(original).status == "succeeded"  # type: ignore[union-attr]
    finally:
        runtime.close()


def test_parser_exposes_saved_plans_and_operation_workflows() -> None:
    parser = build_parser()
    assert parser.parse_args(["plan", "--save", "/tmp/plan.json"]).save == "/tmp/plan.json"
    assert parser.parse_args(["apply", "--plan", "/tmp/plan.json"]).plan == "/tmp/plan.json"
    assert parser.parse_args(["apply", "--resume"]).resume == "latest"
    args = parser.parse_args(["operations", "show", "op-123"])
    assert args.operations_action == "show"
    assert args.operation_id == "op-123"
    filtered = parser.parse_args(["operations", "list", "--command", "apply"])
    assert filtered.command == "operations"
    assert filtered.operation_command == "apply"


def test_historical_version_rollback_rebuilds_executor_after_config_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    created: list[tuple[str, "VersionRollbackExecutor"]] = []
    restored: list[tuple[str, str]] = []

    class VersionRollbackExecutor:
        def __init__(self) -> None:
            desired = str(runtime.config["apps"]["omnitools"]["version"])
            created.append((desired, self))
            self.runtime_checks = 0
            self.applied: list[ApplicationPlan] = []

        def ensure_runtime(self) -> None:
            self.runtime_checks += 1

        def apply_one(self, _operation_id: str, item: ApplicationPlan) -> None:
            self.applied.append(item)

        def start(self, _app_id: str) -> None:
            raise AssertionError("No se esperaba start")

        def stop(self, _app_id: str) -> None:
            raise AssertionError("No se esperaba stop")

    class RecordingRestore:
        def restore(self, app_id: str, source: str) -> None:
            restored.append((app_id, source))

    try:
        runtime.config_store.update(
            lambda data: (data["apps"]["omnitools"].update({"version": "2.0"}) or data)
        )
        runtime.reload()
        runtime.state.upsert_application(
            "omnitools",
            version="2.0",
            enabled=True,
            uses_nas=False,
            module_schema=1,
            module_checksum="current",
            storage_paths={},
            image_lock=[],
        )
        backup_path = tmp_path / "backup-before-upgrade"
        runtime.state.record_backup(
            "backup-version-rollback",
            "omnitools",
            "filesystem",
            str(backup_path),
            "1.0",
            "quiesced",
            "succeeded",
            {},
        )
        item = ApplicationPlan(
            app_id="omnitools",
            name="OmniTools",
            action="upgrade",
            current_version="1.0",
            target_version="2.0",
            dependencies=(),
            storage=(),
            domain=None,
        )
        plan = ExecutionPlan((item,), "now", plan_id="plan-upgrade")
        original = runtime.state.begin_operation("apply", plan=plan.as_dict())
        runtime.state.step(
            original,
            "omnitools",
            "safety-backup",
            "succeeded",
            "backup-version-rollback",
        )
        runtime.state.step(original, "omnitools", "commit", "succeeded")
        runtime.state.finish_operation(original, "succeeded")

        service = OperationCoordinator(
            catalog=runtime.catalog,
            state=runtime.state,
            version_lock=runtime.version_lock,
            config_store=runtime.config_store,
            config_provider=lambda: runtime.config,
            storage_provider=lambda: runtime.storage,
            executor_factory=VersionRollbackExecutor,  # type: ignore[arg-type]
            restore_provider=RecordingRestore,  # type: ignore[arg-type]
            reload_runtime=runtime.reload,
        )
        rollback_id = service.rollback(original)

        assert rollback_id.startswith("op-")
        assert [version for version, _executor in created] == ["2.0", "1.0"]
        assert created[0][1].applied == []
        assert created[1][1].applied[0].target_version == "1.0"
        assert restored == [("omnitools", str(backup_path))]
        assert runtime.config["apps"]["omnitools"]["version"] == "1.0"
    finally:
        runtime.close()
