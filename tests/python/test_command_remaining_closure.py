from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands import common, configuration, lifecycle
from homelab.errors import CancelledError, ConfigurationError, ValidationError
from homelab.models.operation import OperationRecord, OperationStep
from homelab.presentation import HumanPresenter
from homelab.prompts import ScriptedPrompt
from homelab.use_cases.apply import ApplyResult
from homelab.use_cases.lifecycle import BackupResult, StartResult
from homelab.use_cases.operations import OperationsResult
from homelab.use_cases.runtime import RuntimeResult
from homelab.use_cases.status import (
    ApplicationStatus,
    OperationStatus,
    ServiceState,
    StatusResult,
)


class RecordingUi:
    def __init__(self): self.calls=[]
    def json(self, value): self.calls.append(("json", value))
    def ok(self, value): self.calls.append(("ok", value))
    def warning(self, value): self.calls.append(("warning", value))
    def error(self, value): self.calls.append(("error", value))
    def table(self, *value): self.calls.append(("table", value))
    def print(self, value=""): self.calls.append(("print", value))
    def header(self, value): self.calls.append(("header", value))


def runtime_base(*, structured=False):
    ui = RecordingUi()
    context = SimpleNamespace(
        output_json=structured,
        output_json_lines=False,
        assume_yes=True,
        non_interactive=False,
        paths=SimpleNamespace(secrets_dir=Path("/tmp/secrets"), cache_dir=Path("/tmp/cache")),
        source_root=Path("/repo"),
    )
    application = SimpleNamespace()
    return SimpleNamespace(context=context, ui=ui, application=application)


def test_lifecycle_helpers_and_structured_commands(monkeypatch, tmp_path: Path) -> None:
    runtime = runtime_base(structured=True)
    executor = object(); coordinator=object(); manager=object(); lifecycle_use=object(); apply_use=SimpleNamespace(post_apply=lambda: None)
    runtime.application.executor_factory=lambda: executor
    runtime.application.apply=apply_use
    runtime.application.apply.coordinator=coordinator
    runtime.application.domain_manager_factory=lambda: manager
    runtime.application.lifecycle=lifecycle_use
    runtime.application.operations="operations"
    assert lifecycle.build_executor(runtime) is executor
    assert lifecycle._operation_coordinator(runtime) is coordinator
    assert lifecycle._domain_manager(runtime) is manager
    assert lifecycle._lifecycle_use_case(runtime) is lifecycle_use
    lifecycle._post_apply(runtime)
    assert lifecycle._apply_use_case(runtime) is apply_use
    assert lifecycle._operations_use_case(runtime) == "operations"

    runtime.application.apply=SimpleNamespace(execute=lambda request: ApplyResult(None, True), post_apply=lambda: None, coordinator=coordinator)
    lifecycle.cmd_apply(runtime, argparse.Namespace(resume="old"))
    assert runtime.ui.calls[-1][0] == "json"

    runtime.ui.calls.clear()
    runtime.application.lifecycle=SimpleNamespace(
        pull=lambda: ("a",),
        start=lambda: StartResult(("a",), ("b",)),
        stop=lambda: ("a",),
        backup_apps=lambda *_a, **_k: BackupResult(initialized={"repository":"r","repository_id":"id"}),
        restore=lambda *_a, **_k: None,
    )
    lifecycle.cmd_pull(runtime, argparse.Namespace())
    lifecycle.cmd_start(runtime, argparse.Namespace())
    lifecycle.cmd_stop(runtime, argparse.Namespace())
    lifecycle.cmd_backup(runtime, argparse.Namespace(app_id=None, backup_init=True))
    lifecycle.cmd_restore(runtime, argparse.Namespace(app_id="a", source="s", verify_only=True))
    assert sum(call[0] == "json" for call in runtime.ui.calls) == 5
    assert any(call[0] == "warning" for call in runtime.ui.calls)

    runtime.ui.calls.clear()
    runtime.application.lifecycle.backup_apps=lambda *_a, **_k: BackupResult(backups=(("a", {"path":"/b"}),))
    lifecycle.cmd_backup(runtime, argparse.Namespace(app_id=None, backup_init=False))
    assert runtime.ui.calls[-1][0] == "json"

    runtime.application.domains=SimpleNamespace(execute=lambda: SimpleNamespace(applied=True))
    runtime.context.non_interactive=True
    lifecycle.cmd_domains(runtime, argparse.Namespace(configure=False))
    assert runtime.ui.calls[-1] == ("json", {"applied": True})

    runtime.application.runtime=SimpleNamespace(
        install_timers=lambda: RuntimeResult(action="timers", installed_path=tmp_path),
        execute=lambda action, keep: RuntimeResult(action=action, status={"current":"x"}, installed_path=tmp_path),
    )
    lifecycle.cmd_timers(runtime, argparse.Namespace())
    lifecycle.cmd_self(runtime, argparse.Namespace(self_action="status", keep=2))
    assert runtime.ui.calls[-1][0] == "json"
    runtime.application.runtime.execute=lambda *_a, **_k: (_ for _ in ()).throw(ValueError("bad"))
    with pytest.raises(ValidationError):
        lifecycle.cmd_self(runtime, argparse.Namespace(self_action="bad", keep=2))


def test_lifecycle_apply_human_status_and_operations(monkeypatch, tmp_path: Path) -> None:
    runtime = runtime_base(structured=False)
    runtime.settings=SimpleNamespace(storage=SimpleNamespace(pinned=False))
    runtime.storage=SimpleNamespace(configure_automatic=lambda: {"active_backend":"local"})
    saved=[]
    runtime.application.configuration_session=SimpleNamespace(set_storage=lambda value: saved.append(value))
    plan=SimpleNamespace()
    runtime.application.plan=SimpleNamespace(execute=lambda _req: SimpleNamespace(plan=plan))
    runtime.application.apply=SimpleNamespace(execute=lambda _req: ApplyResult("op", False))
    monkeypatch.setattr(lifecycle, "detect_network", lambda _r: None)
    monkeypatch.setattr(lifecycle, "ensure_admin", lambda _r: None)
    lifecycle.cmd_apply(runtime, argparse.Namespace(resume=None, plan=None))
    assert saved and any(call[0]=="ok" for call in runtime.ui.calls)

    runtime.context.assume_yes=False
    monkeypatch.setattr(lifecycle, "confirm", lambda *_a, **_k: False)
    with pytest.raises(CancelledError):
        lifecycle.cmd_apply(runtime, argparse.Namespace(resume=None, plan=None))

    app=ApplicationStatus("a","1",True,ServiceState.ERROR,"bad",True,"2",None)
    op=OperationStatus("op","apply","failed","now","a","step")
    result=StatusResult(False,True,False,"down",{"current":"c","previous":"p"},(app,),(op,),None,("a",),("op",),("warn",))
    runtime.application.status=SimpleNamespace(execute=lambda **_k: result)
    assert lifecycle.cmd_status(runtime, argparse.Namespace(limit=5)) == 3
    assert any(call[0]=="header" for call in runtime.ui.calls)

    result=StatusResult(True,True,True,"ok",{},(app,),(),None,(),(),())
    runtime.application.status.execute=lambda **_k: result
    assert lifecycle.cmd_status(runtime, argparse.Namespace(limit=5)) == 2

    record=OperationRecord("op","apply","failed","now")
    step=OperationStep("op","a","x","failed","detail","now")
    results={
        "list": OperationsResult(records=(record,)),
        "show": OperationsResult(record=record,steps=(step,)),
        "resume": OperationsResult(created_operation_id=None),
        "rollback": OperationsResult(created_operation_id="rb"),
    }
    runtime.application.operations=SimpleNamespace(execute=lambda req: results[req.action])
    runtime.context.assume_yes=True
    for action in results:
        lifecycle.cmd_operations(runtime, argparse.Namespace(operations_action=action,operation_id="op",limit=1,operation_command=None))
    with pytest.raises(ValidationError):
        lifecycle.cmd_operations(runtime, argparse.Namespace(operations_action="bad",operation_id="op",limit=1,operation_command=None))


def test_common_remaining_paths(monkeypatch, tmp_path: Path) -> None:
    runtime=runtime_base()
    runtime.logger=None
    runtime.runner=SimpleNamespace(run=lambda *_a, **_k: SimpleNamespace(stdout=""))
    network=[]
    runtime.application.configuration_session=SimpleNamespace(set_network=lambda value: network.append(value),set_admin=lambda **kw: network.append(kw))
    common.detect_network(runtime)
    assert not network

    warnings=[]
    runtime.ui=SimpleNamespace(warning=lambda value: warnings.append(value))
    runtime.settings=SimpleNamespace(admin=SimpleNamespace(email="bad", user="admin"))
    runtime.context.non_interactive=False
    port=ScriptedPrompt(["stillbad", "real@example.test", "bad user"])
    with pytest.raises(ValidationError):
        common.ensure_admin(runtime, port)
    assert warnings

    runtime.catalog=SimpleNamespace(active=lambda: {"a":object()}, topological_order=lambda ids: tuple(ids), get=lambda app: SimpleNamespace(
        versions=SimpleNamespace(provider_type="static",repository="",recommended="1.2",include_prereleases=False,strip_prefix="v",append_suffix="")
    ))
    runtime.settings=SimpleNamespace(applications={"a":SimpleNamespace(selected=True)},admin=SimpleNamespace(email="real@example.test",user="admin"))
    assert common.selected_ids(runtime)==["a"]
    assert common.latest_for(runtime,"a")=="1.2"

    module=SimpleNamespace(versions=SimpleNamespace(provider_type="github",repository="org/repo",recommended="1",include_prereleases=False,strip_prefix="v",append_suffix=""))
    runtime.catalog.get=lambda _app: module
    class Client:
        def __init__(self,*_a): pass
        def latest_release(self,*_a,**_k): return SimpleNamespace(tag_name="",name="")
    monkeypatch.setattr(common,"GitHubReleaseClient",Client)
    with pytest.raises(ConfigurationError): common.latest_for(runtime,"a")
    Client.latest_release=lambda self,*_a,**_k: SimpleNamespace(tag_name="v2.0",name="")
    assert common.latest_for(runtime,"a")=="2.0"


def test_configuration_remaining_helpers(monkeypatch, tmp_path: Path) -> None:
    runtime=runtime_base()
    runtime.catalog=SimpleNamespace()
    assert isinstance(configuration._use_case(runtime), object)
    runtime.settings=SimpleNamespace(
        storage=SimpleNamespace(to_mapping=lambda:{"active_backend":"local","backup_root":"/b"},backup_root=str(tmp_path)),
        backup=SimpleNamespace(backend="filesystem",restic_repository="",restic_password_file=""),
        duckdns=SimpleNamespace(base_domain=""),
    )
    saved=[]
    runtime.application.configuration_session=SimpleNamespace(
        set_storage=lambda value:saved.append(value),set_backup=lambda **kw:saved.append(kw),set_duckdns=lambda **kw:saved.append(kw),set_application_domain=lambda **kw:saved.append(kw)
    )
    runtime.storage=SimpleNamespace(
        network_mounts=lambda:[],
        configure_automatic=lambda value=None: {"active_backend":"local","backup_root":"/b"},
    )
    runtime.runner=SimpleNamespace(run=lambda *_a,**_k:None)
    runtime.context.non_interactive=True
    configuration.configure_storage(runtime)
    assert saved

    runtime.context.non_interactive=False
    with pytest.raises(ConfigurationError):
        configuration.configure_storage(runtime, ScriptedPrompt(["3",False]))
    with pytest.raises(ConfigurationError):
        configuration.configure_storage(runtime, ScriptedPrompt(["3",True]))

    with pytest.raises(ValidationError):
        configuration.configure_backup(runtime, ScriptedPrompt(["bad"]))
    with pytest.raises(ConfigurationError):
        configuration.configure_backup(runtime, ScriptedPrompt(["restic",str(tmp_path/"r"),str(tmp_path/"pw"),""]))
    with pytest.raises(ValidationError):
        configuration.configure_backup(runtime, ScriptedPrompt(["restic",str(tmp_path/"r"),str(tmp_path/"pw"),"a\nb"]))

    assert configuration._parse_typed_value("null",None,key="x") is None
    with pytest.raises(ValidationError): configuration._parse_typed_value("x",None,key="x")
    with pytest.raises(ValidationError): configuration._parse_typed_value('"\\x"',"",key="x")
    with pytest.raises(ValidationError): configuration._parse_typed_value('1',{},key="x")

    runtime.context.output_json=False; runtime.context.output_json_lines=False
    runtime.ui=RecordingUi()
    configuration._present_config(runtime,[1,2])
    assert runtime.ui.calls[-1][0]=="print"
