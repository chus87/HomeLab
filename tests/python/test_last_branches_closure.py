from __future__ import annotations

import argparse
import json
import signal
import subprocess
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

import homelab
from homelab.command_registry import CommandCategory, CommandSpec, render_command_reference
from homelab.commands import catalog as catalog_commands
from homelab.commands import lifecycle
from homelab.commands.configuration import configure_backup, configure_domains, configure_storage
from homelab.config_migrations import _normalize_applications
from homelab.db import StateStore
from homelab.doctor import Doctor
from homelab.errors import CommandError, HomelabError
from homelab.models import InstalledApplication
from homelab.models.configuration import HomelabSettings, _text
from homelab.operations.backup import BackupManager, _BackupTransaction
from homelab.operations.backup_retention import _managed_backup
from homelab.operations.history import OperationCoordinator
from homelab.operations.nas_watch import NasWatcher
from homelab.operations.restic_backend import ResticBackend
from homelab.planning import Planner
from homelab.process_execution import ProcessTerminator
from homelab.prompts import ScriptedPrompt
from homelab.runner import CommandResult, CommandRunner
from homelab.storage import NasStatus
from homelab.use_cases.configuration import ConfigurationUseCase
from homelab.use_cases.status import StatusUseCase
from test_history_closure import Config, Executor, State, app, backup, make
from test_operation_workflows import configured_runtime


def test_version_registry_and_config_model_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOMELAB_ROOT", raising=False)
    assert homelab._version()
    spec = CommandSpec("plain", "Plain", CommandCategory.DIAGNOSTICS, lambda _p: None)
    assert "plain" in render_command_reference((spec,))
    with pytest.raises(ValueError, match="texto"):
        _text(1, field_name="x")
    data = {"apps": []}
    _normalize_applications(data)
    assert data["apps"] == {}


def test_catalog_and_configuration_branches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        runtime.prompt = ScriptedPrompt([""])
        catalog_commands._show_app_features(runtime, argparse.Namespace(app_id="omnitools"))
        assert catalog_commands._select_apps(runtime, argparse.Namespace()) == 0
        assert catalog_commands._resolve_version(runtime, "omnitools", "custom") == "custom"

        runtime.config_store.update(lambda data: (data["apps"]["omnitools"].update({"selected": True}) or data))
        runtime.reload()
        monkeypatch.setattr(catalog_commands, "latest_for", lambda *_a: (_ for _ in ()).throw(HomelabError("red")))
        assert catalog_commands.cmd_versions(runtime, argparse.Namespace(versions_action="check")) == 0
        runtime.prompt = ScriptedPrompt([""] * 20)
        assert catalog_commands.cmd_versions(runtime, argparse.Namespace(versions_action="select")) == 0

        calls = iter([[], [(tmp_path / "nas", "nfs")], [(tmp_path / "nas", "nfs")]])
        monkeypatch.setattr(runtime.storage, "network_mounts", lambda: next(calls))
        monkeypatch.setattr(runtime.runner, "run", lambda *_a, **_k: CommandResult((), 0, "", "", 0))
        storage = configure_storage(runtime, ScriptedPrompt(["3", True]))
        assert storage["active_backend"] == "nas"
        configure_backup(runtime, ScriptedPrompt(["filesystem"]))
        configure_domains(runtime, ScriptedPrompt(["admin", "", ""]))
    finally:
        runtime.close()


def test_lifecycle_structured_apply_and_status_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    json_values=[]; warnings=[]
    monkeypatch.setattr(lifecycle, "detect_network", lambda _runtime: None)
    monkeypatch.setattr(lifecycle, "ensure_admin", lambda _runtime: None)
    runtime = SimpleNamespace(
        context=SimpleNamespace(output_json=True, output_json_lines=False, assume_yes=True),
        settings=SimpleNamespace(storage=SimpleNamespace(pinned=True)),
        ui=SimpleNamespace(json=json_values.append, warning=warnings.append, ok=lambda *_a:None),
        application=SimpleNamespace(
            plan=SimpleNamespace(execute=lambda _r: SimpleNamespace(plan=SimpleNamespace())),
            apply=SimpleNamespace(execute=lambda _r: SimpleNamespace(operation_id="op")),
            status=SimpleNamespace(execute=lambda **_k: SimpleNamespace(
                configuration_valid=True,docker_available=True,nas_available=True,nas_detail="ok",runtime={},
                applications=(),recent_operations=(),last_backup=None,overdue_backups=(),interrupted_operations=(),warnings=("warn",),ok=True
            )),
        ),
    )
    assert lifecycle.cmd_apply(runtime, argparse.Namespace(plan=None)) == 0
    assert lifecycle.cmd_status(runtime, argparse.Namespace(limit=1)) == 0
    assert json_values and warnings == ["warn"]


def test_state_store_legacy_and_close_branches(tmp_path: Path) -> None:
    legacy = tmp_path / "state.json"
    legacy.write_text(json.dumps({"installed": {"bad": 1, "ok": {"version": "1"}}, "nas": {"available": True}}))
    backup_path = legacy.with_name(legacy.name + ".v31-backup")
    backup_path.write_text("existing")
    store = StateStore(tmp_path / "state.db", legacy).open()
    store.mark_abandoned_operations()
    assert store.installed_application("ok") is not None
    store.close()
    store.close()


def test_backup_backend_retention_and_history_successful_restore(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = BackupManager.__new__(BackupManager)
    manager._persist_restic_backup = lambda transaction, *, retention: "restic:id"  # type: ignore[method-assign]
    transaction = _BackupTransaction(
        "a", SimpleNamespace(), SimpleNamespace(), {}, "restic", "id",
        tmp_path, tmp_path, tmp_path, tmp_path / "external", [], {},
    )
    assert manager._persist_backup(transaction, retention=False) == "restic:id"

    item = tmp_path / "2026-01-01_00-00-00-abcdef12"
    item.mkdir()
    (item / "manifest.json").write_text("{}")
    (item / "SHA256SUMS").symlink_to(item / "missing")
    assert _managed_backup(tmp_path, item) is None

    service, state, config, executor = make()
    state.installed = SimpleNamespace(version="2")
    executor.fail = RuntimeError("apply")
    service.config_provider=lambda:{"apps":{"a":{"version":"9"}}}
    with pytest.raises(RuntimeError, match="apply"):
        service._rollback_version("rb", app(), backup())
    assert len(config.values) == 2


def test_process_terminator_remaining_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    class Process:
        pid=1
        def __init__(self, polls): self.polls=iter(polls); self.waited=[]
        def poll(self): return next(self.polls)
        def wait(self, timeout=None): self.waited.append(timeout); return 0
    process=Process([0])
    monkeypatch.setattr("homelab.process_execution.os.killpg", lambda *_a: (_ for _ in ()).throw(ProcessLookupError()))
    ProcessTerminator.terminate(process, 0.1)

    calls=iter([None, ProcessLookupError()])
    def killpg(*_a):
        outcome=next(calls)
        if isinstance(outcome, BaseException): raise outcome
    process=Process([0])
    monkeypatch.setattr("homelab.process_execution.os.killpg", killpg)
    ProcessTerminator.terminate(process, 0.1)


def test_runtime_storage_usecase_and_status_branches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        with pytest.raises(RuntimeError, match="apps"):
            runtime._ensure_app_defaults({"apps": []})
        raw = runtime.config
        raw["apps"]["omnitools"] = {"selected": False}
        normalized = runtime._ensure_app_defaults(raw)
        assert "version" in normalized["apps"]["omnitools"]
        lock_calls=[]
        monkeypatch.setattr("homelab.runtime.file_lock", lambda path, timeout: lock_calls.append((path,timeout)) or nullcontext())
        with runtime.maintenance(12): pass
        assert lock_calls

        root=tmp_path/"nas"/"dockers"; root.mkdir(parents=True)
        runtime.storage.config["storage"]["nas_root"] = str(root)
        monkeypatch.setattr(runtime.storage, "require_nas_path", lambda *_a, **_k: NasStatus(True, root.parent, "nfs", "ok"))
        resource=SimpleNamespace(id="data", write_ids=(), fallback_mode=0o750)
        catalog=SimpleNamespace(get=lambda _id: SimpleNamespace(storage=(resource,)))
        runtime.storage.prepare_paths("a", catalog, {"data": str(root/"a")})

        settings=HomelabSettings.from_mapping(runtime.config)
        assert ConfigurationUseCase(None).set_application_domain(settings, app_id="omnitools", domain="", access="none")

        installed=InstalledApplication("a","1",True,False,1,"x",{},(),None,None)
        status=StatusUseCase.__new__(StatusUseCase)
        status.settings=settings
        status.docker=SimpleNamespace(project_running=lambda _p:True, container_state_models=lambda _p:())
        status.catalog=SimpleNamespace(get=lambda _id:SimpleNamespace(versions=SimpleNamespace(recommended="1")))
        status.apps_root=tmp_path
        result=status._application(installed, docker_available=True, warnings=[])
        assert result.health == "unknown"
    finally:
        runtime.close()


def test_nas_watcher_false_running_and_no_logger(tmp_path: Path) -> None:
    class State:
        def __init__(self): self.meta={"nas_candidate":"0","nas_candidate_count":"1"}; self.updated=[]
        def nas_record(self): return SimpleNamespace(stopped_apps=())
        def get_metadata(self,k,d=""): return self.meta.get(k,d)
        def set_metadata(self,k,v): self.meta[k]=v
        def installed_applications(self): return (SimpleNamespace(app_id="a",enabled=True,uses_nas=True,version="1",storage_paths={}),)
        def update_nas(self,*args): self.updated.append(args)
    state=State(); catalog=SimpleNamespace(modules={"a":1},topological_order=lambda ids:list(ids))
    watcher=NasWatcher(SimpleNamespace(),{"local_root":str(tmp_path),"storage":{}},catalog,state,
        SimpleNamespace(project_running=lambda _p:False,compose=lambda *_a,**_k:None),
        SimpleNamespace(nas_status=lambda:SimpleNamespace(available=False,detail="down")),SimpleNamespace(),None)
    watcher._check_locked()
    assert state.updated[-1][0] is False

    state.meta={"nas_candidate":"1","nas_candidate_count":"1"}; state.nas_record=lambda:SimpleNamespace(stopped_apps=("a",))
    watcher.storage=SimpleNamespace(nas_status=lambda:SimpleNamespace(available=True,detail="up"))
    watcher.docker=SimpleNamespace(compose=lambda *_a,**_k: (_ for _ in ()).throw(OSError("fail")))
    watcher.health=SimpleNamespace(wait=lambda *_a:None)
    watcher._check_locked()
    assert state.updated[-1][1] == ["a"]


def test_restic_destination_without_nas_and_existing_initialize(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    password=tmp_path/"pw"; password.write_text("x")
    config={"backup":{"restic_repository":str(tmp_path/"repo"),"restic_password_file":str(password)},"storage":{}}
    state=SimpleNamespace(record_backup_repository=lambda *_a,**_k:None)
    results=iter([CommandResult((),0,"{}","",0)])
    backend=ResticBackend(config,SimpleNamespace(run=lambda *_a,**_k:next(results)),state,SimpleNamespace())
    monkeypatch.setattr("homelab.operations.restic_backend.shutil.which",lambda _n:"/usr/bin/restic")
    monkeypatch.setattr(backend,"repository_id",lambda:"id")
    assert backend._validate_destination(create=False)==("","local")
    assert backend.initialize()=="id"


def test_final_seven_lines_and_remaining_branches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Runner: validación explícita del contador de reintentos.
    with pytest.raises(ValueError, match="retries"):
        CommandRunner(dry_run=True).run(["x"], retries=-1)

    # StateStore: estado heredado sin mapa de aplicaciones, pero con estado NAS.
    legacy = tmp_path / "legacy-nonmapping.json"
    legacy.write_text(json.dumps({"installed": [], "nas": {"available": False}}))
    with StateStore(tmp_path / "legacy.db", legacy) as store:
        assert store.nas_record().available is False

    # Backup Restic: no verificar y no ejecutar retención.
    manager = BackupManager.__new__(BackupManager)
    manager.config = {"backup": {"verify_after_backup": False}, "schedules": {"retention": 2}}
    calls: list[str] = []
    manager.restic = SimpleNamespace(
        backup=lambda *_a: "snap",
        verify_snapshot=lambda _s: calls.append("verify"),
        forget=lambda *_a: calls.append("forget"),
    )
    transaction = _BackupTransaction(
        "a", SimpleNamespace(), SimpleNamespace(), {}, "restic", "id",
        tmp_path, tmp_path / "temp", tmp_path / "payload", tmp_path / "external", [], {},
    )
    transaction.temp.mkdir()
    transaction.payload.mkdir()
    assert manager._persist_restic_backup(transaction, retention=False) == "restic:snap"
    assert calls == []

    # Watcher NAS: segundo muestreo todavía dentro del debounce.
    state = SimpleNamespace(
        meta={"nas_candidate": "1", "nas_candidate_count": "0"},
        nas_record=lambda: SimpleNamespace(stopped_apps=()),
        get_metadata=lambda key, default="": state.meta.get(key, default),
        set_metadata=lambda key, value: state.meta.__setitem__(key, value),
    )
    watcher = NasWatcher(
        SimpleNamespace(), {"local_root": str(tmp_path), "storage": {}},
        SimpleNamespace(), state, SimpleNamespace(),
        SimpleNamespace(nas_status=lambda: SimpleNamespace(available=True, detail="ok")),
        SimpleNamespace(), None,
    )
    watcher._check_locked()
    assert state.meta["nas_candidate_count"] == "1"

    # Storage: rama NAS en prepare_paths y ramas sin mkdir/chmod.
    runtime = configured_runtime(tmp_path / "runtime", monkeypatch)
    try:
        root = tmp_path / "nas-root"
        root.mkdir()
        storage = runtime.storage
        storage.config["storage"]["nas_root"] = str(root)
        monkeypatch.setattr(storage, "require_nas_path", lambda *_a, **_k: NasStatus(True, root, "nfs", "ok"))
        resource = SimpleNamespace(id="data", write_ids=(), fallback_mode=0o750)
        storage.prepare_paths("a", SimpleNamespace(get=lambda _id: SimpleNamespace(storage=(resource,))), {"data": str(root / "data")})
        missing = tmp_path / "missing-no-permissions"
        storage.apply_permissions("a", resource, missing)
    finally:
        runtime.close()


def test_planner_nonrecommended_downgrade_warnings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        runtime.config_store.update(lambda data: (data["apps"]["omnitools"].update({"selected": True}) or data))
        runtime.reload()
        planner = Planner(runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage)
        monkeypatch.setattr(planner.versions, "selected", lambda *_a: "0.5.0")
        current = InstalledApplication("omnitools", "0.6.0", True, False, 1, "old", {}, (), None, None)
        result = planner._build_selected_plan("omnitools", current)
        assert result.action == "downgrade"
        assert len(result.warnings) == 2
    finally:
        runtime.close()


def test_history_resume_without_legacy_preconditions(monkeypatch: pytest.MonkeyPatch) -> None:
    service, state, _config, executor = make()
    original = __import__("homelab.models", fromlist=["ExecutionPlan"]).ExecutionPlan((app(),), "now", plan_id="legacy")
    from homelab.models.operation import OperationRecord
    state.record_value = OperationRecord("op", "apply", "failed", "now", plan=original.as_dict())
    current = __import__("homelab.models", fromlist=["ExecutionPlan"]).ExecutionPlan((app(),), "now")
    monkeypatch.setattr("homelab.operations.history.compute_plan_preconditions", lambda *_a: SimpleNamespace())
    monkeypatch.setattr("homelab.operations.history.Planner", lambda *_a, **_k: SimpleNamespace(build=lambda: current))
    assert service.resume("op") == "resumed"
    assert executor.calls


def test_doctor_success_storage_runtime_credentials_and_restic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    doctor = Doctor.__new__(Doctor)
    doctor.findings = []
    local = tmp_path / "local"; local.mkdir()
    backups = tmp_path / "backups"; backups.mkdir()
    credentials = tmp_path / "credentials"; credentials.write_text("ok")
    doctor.config = {
        "local_root": str(local),
        "storage": {"nas_mount": "", "backup_root": str(backups)},
        "backup": {"backend": "restic"},
    }
    doctor.context = SimpleNamespace(paths=SimpleNamespace(credentials_file=credentials))
    doctor.storage = SimpleNamespace(validate_backup_root=lambda *_a, **_k: None)
    monkeypatch.setattr("homelab.doctor.shutil.disk_usage", lambda _p: SimpleNamespace(free=50, total=100))
    doctor._check_storage()

    doctor._backup_freshness = lambda: None  # type: ignore[method-assign]
    doctor._timers = lambda: None  # type: ignore[method-assign]
    real_path = Path
    class FakeExecutable:
        def exists(self): return True
    class FakeCurrent:
        def is_symlink(self): return True
        def __truediv__(self, _name): return FakeExecutable()
        def resolve(self): return real_path("/opt/homelab-installer/releases/current")
    monkeypatch.setattr("homelab.doctor.Path", lambda value: FakeCurrent() if str(value) == "/opt/homelab-installer/current" else real_path(value))
    doctor._check_operational_state()
    names = {finding.name for finding in doctor.findings}
    assert "Espacio de backups" in names
    assert "Runtime permanente" in names
    assert "Credenciales exportadas" in names
    assert "Cifrado de backups" not in names


def test_logging_rollover_when_tracked_path_disappears(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from homelab.logging import SecureRotatingFileHandler
    handler = SecureRotatingFileHandler(tmp_path / "real.log")
    handler.path = tmp_path / "missing.log"
    handler.doRollover()
    handler.close()
