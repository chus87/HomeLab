from __future__ import annotations

import argparse
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands import lifecycle
from homelab.doctor import Finding
from homelab.errors import CancelledError, ValidationError
from homelab.models import (
    ApplicationPlan,
    DomainChange,
    ExecutionPlan,
    OperationRecord,
    OperationStep,
    PlanPreconditions,
    StorageChange,
)
from homelab.use_cases import (
    ApplyResult,
    BackupResult,
    DoctorResult,
    DomainsResult,
    OperationsResult,
    PlanResult,
    RuntimeResult,
    StartResult,
)


class Ui:
    def __init__(self) -> None:
        self.tables: list[tuple[list[object], list[object]]] = []
        self.json_values: list[object] = []
        self.messages: list[tuple[str, str]] = []

    def table(self, headers, rows) -> None:
        self.tables.append((list(headers), list(rows)))

    def json(self, value) -> None:
        self.json_values.append(value)

    def ok(self, message: str) -> None:
        self.messages.append(("ok", message))

    def warning(self, message: str) -> None:
        self.messages.append(("warning", message))

    def error(self, message: str) -> None:
        self.messages.append(("error", message))

    def print(self, message: str = "") -> None:
        self.messages.append(("print", str(message)))


def plan() -> ExecutionPlan:
    app = ApplicationPlan(
        app_id="demo",
        name="Demo",
        action="upgrade",
        current_version="1.0",
        target_version="2.0",
        dependencies=(),
        storage=(StorageChange("data", "local", "/srv/demo", True),),
        domain=DomainChange("demo.example.test", "lan"),
        warnings=("revisar",),
    )
    return ExecutionPlan(
        (app,),
        "2026-01-01T00:00:00+00:00",
        preconditions=PlanPreconditions("a", "b", "c", "d"),
        plan_id="plan-1",
    )


def runtime(*, output_json: bool = False):
    ui = Ui()
    return SimpleNamespace(
        context=SimpleNamespace(
            output_json=output_json,
            assume_yes=False,
            non_interactive=True,
            paths=SimpleNamespace(credentials_file=Path("/tmp/credentials"), user="tester"),
        ),
        ui=ui,
        catalog=SimpleNamespace(),
        config={"apps": {}, "duckdns": {"base_domain": ""}},
        settings=SimpleNamespace(storage=SimpleNamespace(pinned=True)),
        state=SimpleNamespace(installed_application=lambda _app: None),
        version_lock=SimpleNamespace(),
        storage=SimpleNamespace(),
        config_store=SimpleNamespace(),
        runner=SimpleNamespace(),
        docker=SimpleNamespace(),
        lock_data={},
        logger=SimpleNamespace(),
        health=SimpleNamespace(),
        secrets=SimpleNamespace(),
        hooks=SimpleNamespace(),
        backup=SimpleNamespace(),
        restore=SimpleNamespace(),
        maintenance=lambda _seconds: nullcontext(),
        reload=lambda: None,
    )


def ns(**values):
    return argparse.Namespace(**values)


def test_plan_presenters_human_and_json(monkeypatch, tmp_path: Path) -> None:
    result = PlanResult(plan(), plan().as_dict(), tmp_path / "plan.json")

    class UseCase:
        def __init__(self, _planner) -> None:
            pass

        def execute(self, request):
            assert request.save_to == tmp_path / "plan.json"
            return result

    rt = runtime()
    rt.application = SimpleNamespace(plan=UseCase(None))
    assert lifecycle.cmd_plan(rt, ns(save=str(tmp_path / "plan.json"))) == 0
    assert rt.ui.tables[-1][1][0][:4] == ("demo", "upgrade", "1.0", "2.0")
    assert ("warning", "demo: revisar") in rt.ui.messages
    assert ("print", "Plan: plan-1") in rt.ui.messages

    rt = runtime(output_json=True)
    rt.application = SimpleNamespace(plan=UseCase(None))
    lifecycle.cmd_plan(rt, ns(save=str(tmp_path / "plan.json")))
    assert rt.ui.json_values[-1]["saved_to"] == str(tmp_path / "plan.json")


def test_apply_resume_normal_and_cancellation(monkeypatch) -> None:
    class Apply:
        def __init__(self, results):
            self.results = iter(results)
            self.requests = []

        def execute(self, request):
            self.requests.append(request)
            return next(self.results)

    rt = runtime()
    fake = Apply([ApplyResult(None, True), ApplyResult("op-2", True)])
    monkeypatch.setattr(lifecycle, "_apply_use_case", lambda _runtime: fake)
    monkeypatch.setattr(lifecycle, "confirm", lambda *_args, **_kwargs: True)
    lifecycle.cmd_apply(rt, ns(resume="latest"))
    lifecycle.cmd_apply(rt, ns(resume="op-1"))
    assert ("ok", "La operación no tiene aplicaciones pendientes") in rt.ui.messages
    assert ("ok", "Operación reanudada correctamente: op-2") in rt.ui.messages

    monkeypatch.setattr(lifecycle, "confirm", lambda *_args, **_kwargs: False)
    with pytest.raises(CancelledError):
        lifecycle.cmd_apply(rt, ns(resume="latest"))

    rt = runtime()
    rt.context.assume_yes = True
    monkeypatch.setattr(lifecycle, "detect_network", lambda _runtime: None)
    monkeypatch.setattr(lifecycle, "ensure_admin", lambda _runtime: None)
    fake = Apply([ApplyResult("op-applied", False)])
    monkeypatch.setattr(lifecycle, "_apply_use_case", lambda _runtime: fake)
    rt.application = SimpleNamespace(
        plan=SimpleNamespace(execute=lambda _request: PlanResult(plan(), plan().as_dict())),
    )
    lifecycle.cmd_apply(rt, ns(resume=None, plan=None))
    assert fake.requests[0].plan == plan()
    assert rt.ui.messages[-1] == ("ok", "Plan aplicado correctamente: op-applied")


def test_lifecycle_commands_present_results(monkeypatch) -> None:
    calls: list[tuple[object, ...]] = []

    class UseCase:
        def pull(self):
            calls.append(("pull",))

        def start(self):
            calls.append(("start",))
            return StartResult(("demo",), ("nas-app",))

        def stop(self):
            calls.append(("stop",))

        def backup_apps(self, app_id, *, initialize):
            calls.append(("backup", app_id, initialize))
            if initialize:
                return BackupResult(initialized={"repository": "/repo", "repository_id": "rid"})
            return BackupResult(backups=((app_id or "demo", {"path": "/backup/demo"}),))

        def restore(self, app_id, source, *, verify_only):
            calls.append(("restore", app_id, source, verify_only))

    monkeypatch.setattr(lifecycle, "_lifecycle_use_case", lambda _runtime: UseCase())
    rt = runtime()
    lifecycle.cmd_pull(rt, ns())
    lifecycle.cmd_start(rt, ns())
    lifecycle.cmd_stop(rt, ns())
    lifecycle.cmd_backup(rt, ns(app_id="demo", backup_init=False))
    lifecycle.cmd_restore(rt, ns(app_id="demo", source="/backup", verify_only=True))
    assert ("warning", "nas-app: no se arranca porque el NAS no está disponible") in rt.ui.messages
    assert ("ok", "Backup de demo: /backup/demo") in rt.ui.messages
    assert ("ok", "Backup verificado") in rt.ui.messages

    lifecycle.cmd_backup(rt, ns(app_id=None, backup_init=True))
    assert ("ok", "Repositorio Restic preparado: /repo (rid)") in rt.ui.messages
    rt.context.output_json = True
    lifecycle.cmd_backup(rt, ns(app_id=None, backup_init=True))
    assert rt.ui.json_values[-1]["repository_id"] == "rid"
    assert ("restore", "demo", "/backup", True) in calls


def test_doctor_domains_timers_and_self_commands(monkeypatch, tmp_path: Path) -> None:
    findings = (
        Finding("ok", "Python", "correcto"),
        Finding("warning", "Docker", "detenido"),
        Finding("error", "NAS", "ausente"),
    )

    class DoctorUseCase:
        def execute(self, request):
            assert request.preflight is True
            return DoctorResult(2, findings)

    rt = runtime()
    rt.application = SimpleNamespace(doctor=DoctorUseCase())
    assert lifecycle.cmd_doctor(rt, ns(mode="preflight")) == 2
    assert {kind for kind, _message in rt.ui.messages} >= {"ok", "warning", "error"}
    rt = runtime(output_json=True)
    rt.application = SimpleNamespace(doctor=DoctorUseCase())
    lifecycle.cmd_doctor(rt, ns(mode="preflight"))
    assert rt.ui.json_values[-1]["exit_code"] == 2

    applied: list[str] = []
    rt = runtime()
    rt.context.non_interactive = False
    monkeypatch.setattr(lifecycle, "configure_domains", lambda _runtime: applied.append("configured"))

    class DomainsUseCase:
        def execute(self):
            applied.append("applied")
            return DomainsResult(True)

    installs: list[str] = []

    class RuntimeUseCases:
        def install_timers(self):
            installs.extend(("runtime", "systemd"))
            return RuntimeResult("timers", installed_path=tmp_path / "release")

        def execute(self, action, *, keep=3):
            if action == "install":
                installs.append("runtime")
                return RuntimeResult(action, installed_path=tmp_path / "release")
            if action == "status":
                return RuntimeResult(action, status={"current": "/release", "previous": "no disponible", "binary": "/bin/homelab"})
            if action in {"rollback", "verify"}:
                installs.append(action)
                return RuntimeResult(action)
            if action == "prune":
                installs.append(f"prune-{keep}")
                return RuntimeResult(action)
            raise ValueError(action)

    rt.application = SimpleNamespace(domains=DomainsUseCase(), runtime=RuntimeUseCases())
    lifecycle.cmd_domains(rt, ns(configure=False))
    assert applied == ["configured", "applied"]
    lifecycle.cmd_timers(rt, ns())
    lifecycle.cmd_self(rt, ns(self_action="install", keep=3))
    lifecycle.cmd_self(rt, ns(self_action="status", keep=3))
    lifecycle.cmd_self(rt, ns(self_action="rollback", keep=3))
    lifecycle.cmd_self(rt, ns(self_action="verify", keep=3))
    lifecycle.cmd_self(rt, ns(self_action="prune", keep=2))
    assert installs == ["runtime", "systemd", "runtime", "rollback", "verify", "prune-2"]
    with pytest.raises(ValidationError, match="desconocido"):
        lifecycle.cmd_self(rt, ns(self_action="otro", keep=3))


def test_operations_presenters_confirmations_and_unknown(monkeypatch) -> None:
    record = OperationRecord("op-1", "apply", "failed", "start", current_app="demo", current_step="pull")
    step = OperationStep("op-1", "demo", "pull", "failed", "fallo", "start")
    results = {
        "list": OperationsResult(records=(record,)),
        "show": OperationsResult(record=record, steps=(step,)),
        "resume": OperationsResult(created_operation_id=None),
        "rollback": OperationsResult(created_operation_id="op-rb"),
    }

    class UseCase:
        def execute(self, request):
            return results[request.action]

    monkeypatch.setattr(lifecycle, "_operations_use_case", lambda _runtime: UseCase())
    monkeypatch.setattr(lifecycle, "confirm", lambda *_args, **_kwargs: True)
    rt = runtime()
    for action in ("list", "show", "resume", "rollback"):
        lifecycle.cmd_operations(
            rt,
            ns(operations_action=action, operation_id="op-1", limit=5, operation_command=None),
        )
    assert rt.ui.tables
    assert ("ok", "No quedan aplicaciones pendientes") in rt.ui.messages
    assert ("ok", "Rollback completado: op-rb") in rt.ui.messages

    rt = runtime(output_json=True)
    lifecycle.cmd_operations(rt, ns(operations_action="list", operation_id="latest", limit=5, operation_command=None))
    lifecycle.cmd_operations(rt, ns(operations_action="show", operation_id="op-1", limit=5, operation_command=None))
    assert isinstance(rt.ui.json_values[0], list)
    assert rt.ui.json_values[1]["operation"]["operation_id"] == "op-1"

    monkeypatch.setattr(lifecycle, "confirm", lambda *_args, **_kwargs: False)
    with pytest.raises(CancelledError):
        lifecycle.cmd_operations(rt, ns(operations_action="rollback", operation_id="op-1", limit=5, operation_command=None))
    with pytest.raises(ValidationError, match="desconocido"):
        lifecycle.cmd_operations(rt, ns(operations_action="otro", operation_id="op-1", limit=5, operation_command=None))


def test_internal_commands(monkeypatch) -> None:
    calls: list[str] = []

    class Watcher:
        def __init__(self, *_args) -> None:
            pass

        def check(self):
            calls.append("nas")

    class Duck:
        def __init__(self, token, _logger) -> None:
            assert str(token).endswith("duckdns-token")

        def update(self, base):
            calls.append(base)

    monkeypatch.setattr(lifecycle, "NasWatcher", Watcher)
    monkeypatch.setattr(lifecycle, "DuckDnsClient", Duck)
    rt = runtime()
    lifecycle.cmd_internal(rt, ns(internal_action="nas-watch"))
    lifecycle.cmd_internal(rt, ns(internal_action="duckdns-update"))
    assert calls == ["nas"]
    rt.config["duckdns"]["base_domain"] = "home.duckdns.org"
    lifecycle.cmd_internal(rt, ns(internal_action="duckdns-update"))
    assert calls[-1] == "home.duckdns.org"
    with pytest.raises(ValidationError, match="desconocido"):
        lifecycle.cmd_internal(rt, ns(internal_action="otro"))
