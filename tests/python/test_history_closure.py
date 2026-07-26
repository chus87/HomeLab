from __future__ import annotations

from types import SimpleNamespace

import pytest

from homelab.errors import ConflictError, RollbackError, ValidationError
from homelab.models import ApplicationPlan, BackupRecord, ExecutionPlan, PlanPreconditions
from homelab.models.operation import OperationRecord
from homelab.operations.history import OperationCoordinator


def app(action="upgrade", *, current="1", target="2", app_id="a"):
    return ApplicationPlan(app_id, app_id, action, current, target, (), (), None, input_sha256="i", desired_checksum="d")


def plan(*items):
    return ExecutionPlan(tuple(items), "now", preconditions=PlanPreconditions("c","l","k","s"), plan_id="p")


def backup(status="succeeded"):
    return BackupRecord("b","a","filesystem","/backup","1","application",status,"now",None,{})


class State:
    def __init__(self):
        self.record_value=None; self.resumable=None; self.completed=set(); self.backup=None; self.installed=None
        self.finished=[]; self.steps=[]; self.begun=[]; self.marked=[]; self.detail=""
    def operation(self, _id): return self.record_value
    def resumable_operation_record(self, _cmd): return self.resumable
    def completed_operation_apps(self, _id): return set(self.completed)
    def operation_step_detail(self,*_a): return self.detail
    def backup_record(self,_id): return self.backup
    def installed_application(self,_id): return self.installed
    def begin_operation(self,*args,**kwargs): self.begun.append((args,kwargs)); return "rollback-id"
    def finish_operation(self,*args,**kwargs): self.finished.append((args,kwargs))
    def step(self,*args): self.steps.append(args)
    def mark_operation_rolled_back(self,*args): self.marked.append(args)


class Config:
    def __init__(self): self.fail=False; self.values=[]
    def update(self, fn):
        if self.fail: raise OSError("save")
        data={"apps":{"a":{"version":"2"}}}; self.values.append(fn(data))


class Executor:
    def __init__(self): self.calls=[]; self.fail=None
    def execute(self,*args,**kwargs): self.calls.append(("execute",args,kwargs)); return "resumed"
    def ensure_runtime(self): self.calls.append(("runtime",))
    def apply_one(self,*args):
        self.calls.append(("apply_one",)+args)
        if self.fail: raise self.fail
    def start(self,app): self.calls.append(("start",app))
    def stop(self,app): self.calls.append(("stop",app))


def make(state=None, config=None, executor=None, restore=None):
    state=state or State(); config=config or Config(); executor=executor or Executor()
    return OperationCoordinator(
        catalog=SimpleNamespace(), state=state, version_lock=SimpleNamespace(), config_store=config,
        config_provider=lambda:{"apps":{"a":{"version":"2"}}}, storage_provider=lambda:SimpleNamespace(),
        executor_factory=lambda:executor, restore_provider=lambda:restore or SimpleNamespace(restore=lambda *_a:None),
        reload_runtime=lambda:None,
    ), state, config, executor


def record(status="failed", plan_value=None):
    return OperationRecord("op","apply",status,"now",plan=plan_value)


def test_record_validation_paths() -> None:
    service,state,_,_=make()
    state.resumable=record(plan_value=plan(app()).as_dict())
    assert service._record("latest").operation_id=="op"
    state.record_value=None
    with pytest.raises(ValidationError): service._record("missing")
    state.record_value=record(status="running",plan_value=plan(app()).as_dict())
    with pytest.raises(ConflictError,match="reanudar"): service._record("op",resumable=True)
    state.record_value=record(status="failed",plan_value=None)
    with pytest.raises(ConflictError,match="plan persistido"): service._record("op")


def test_resume_incompatible_and_empty(monkeypatch) -> None:
    service,state,_,executor=make()
    original=plan(app())
    state.record_value=record(plan_value=original.as_dict())
    monkeypatch.setattr("homelab.operations.history.compute_plan_preconditions",lambda *_a:PlanPreconditions("c","l","changed","s"))
    with pytest.raises(ConflictError,match="catálogo"): service.resume("op")

    monkeypatch.setattr("homelab.operations.history.compute_plan_preconditions",lambda *_a:original.preconditions)
    state.completed={"a"}
    assert service.resume("op") is None
    assert not executor.calls


def test_prepare_backups_and_rollback_version_failures() -> None:
    service,state,config,executor=make()
    rec=record(plan_value=plan(app()).as_dict())
    state.detail=""
    with pytest.raises(ConflictError,match="backup"): service._prepare_rollback_backups(rec,[app()])
    state.detail="b"; state.backup=backup("failed")
    with pytest.raises(ConflictError,match="backup"): service._prepare_rollback_backups(rec,[app()])
    state.backup=backup();
    with pytest.raises(ConflictError,match="versión anterior"): service._prepare_rollback_backups(rec,[app(current=None)])

    with pytest.raises(RollbackError,match="versión anterior"):
        service._rollback_version("rb",app(current=None),backup())
    state.installed=None
    with pytest.raises(RollbackError,match="instalada"):
        service._rollback_version("rb",app(),backup())

    state.installed=SimpleNamespace(version="2")
    executor.fail=RuntimeError("apply")
    service.config_provider=lambda:{"apps":{"a":{"version":""}}}
    with pytest.raises(RuntimeError,match="apply"):
        service._rollback_version("rb",app(),backup())

    service.config_provider=lambda:{"apps":{"a":{"version":"9"}}}
    config.fail=True
    with pytest.raises(OSError):
        service._rollback_version("rb",app(),backup())


def test_rollback_items_and_failure_recording() -> None:
    service,state,_,executor=make()
    service._rollback_item("rb",app("stop"),{},executor)
    service._rollback_item("rb",app("start"),{},executor)
    service._rollback_item("rb",app("unchanged"),{},executor)
    assert ("start","a") in executor.calls and ("stop","a") in executor.calls
    service._record_failed_rollback("rb",0,RuntimeError("x"))
    service._record_failed_rollback("rb",1,RuntimeError("x"))
    assert state.finished[0][0][1]=="failed" and state.finished[1][0][1]=="partially_succeeded"


def test_rollback_rejections_and_partial_failure(monkeypatch) -> None:
    service,state,_,executor=make()
    state.record_value=record(status="failed",plan_value=plan(app("stop")).as_dict())
    with pytest.raises(ConflictError,match="no admite"): service.rollback("op")

    state.record_value=record(status="succeeded",plan_value=plan(app("stop")).as_dict())
    state.completed=set()
    with pytest.raises(ConflictError,match="reversibles"): service.rollback("op")

    state.completed={"a"}
    monkeypatch.setattr(service,"_rollback_item",lambda *_a: (_ for _ in ()).throw(RuntimeError("rollback")))
    with pytest.raises(RuntimeError,match="rollback"): service.rollback("op")
    assert state.finished[-1][0][1]=="failed"
