from __future__ import annotations

import builtins
import json
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.autocomplete import generate_completion
from homelab.command_registry import (
    CommandCategory,
    command_spec,
    command_specs,
    grouped_commands,
    render_command_reference,
)
from homelab.errors import CancelledError, ErrorCode, HomelabError, ValidationError
from homelab.models.operation import OperationRecord
from homelab.models.state import InstalledApplication, NasState
from homelab.presentation import HumanPresenter, JsonLinesPresenter, JsonPresenter, to_primitive
from homelab.prompts import (
    ConsolePrompt,
    NonInteractivePrompt,
    PromptOption,
    ScriptedPrompt,
    default_prompt,
)
from homelab.tui.presenters import StatusTextPresenter
from homelab.tui.widgets import OperationProgress
from homelab.use_cases.application_management import ApplicationManagementUseCase
from homelab.use_cases.configuration_session import ConfigurationSessionUseCase
from homelab.use_cases.runtime import RuntimeUseCases
from homelab.use_cases.status import ServiceState, StatusUseCase


class ExampleEnum(StrEnum):
    VALUE = "value"


@dataclass(frozen=True)
class Payload:
    path: Path
    when: datetime
    day: date
    state: ExampleEnum


def test_presenters_convert_supported_values_and_envelopes(tmp_path: Path) -> None:
    value = Payload(tmp_path / "x", datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc), date(2026, 1, 2), ExampleEnum.VALUE)
    primitive = to_primitive({"payload": value, "items": (Path("a"), {1, 2})})
    assert primitive["payload"]["state"] == "value"  # type: ignore[index]
    assert primitive["payload"]["day"] == "2026-01-02"  # type: ignore[index]

    human = HumanPresenter()
    assert human.success(None, warnings=["ignored"], meta={}) == ""
    assert human.success("ok", warnings=[], meta={}) == "ok"
    error = HomelabError("fallo", code=ErrorCode.INTERNAL_ERROR, retryable=True, hint="reintenta")
    assert human.failure(error, meta={}) == "fallo"
    assert human.event("paso", 2) == "paso: 2"

    success = json.loads(JsonPresenter().success(value, warnings=["aviso"], meta={"n": 1}))
    assert success["ok"] is True and success["warnings"] == ["aviso"]
    failure = json.loads(JsonPresenter().failure(error, meta={"command": "status"}))
    assert failure["error"]["code"] == "INTERNAL_ERROR"
    assert json.loads(JsonPresenter().event("progress", {"done": 1}))["event"] == "progress"

    lines = JsonLinesPresenter()
    assert json.loads(lines.success({"x": 1}, warnings=[], meta={}))["event"] == "result"
    assert json.loads(lines.failure(error, meta={}))["event"] == "error"


def test_prompt_adapters_cover_console_noninteractive_and_scripted(capsys, monkeypatch) -> None:
    answers = iter(["", "texto", "2", "bad", "one"])
    prompt = ConsolePrompt(input_func=lambda _label: next(answers), secret_func=lambda _label: " secreto ")
    assert prompt.confirm("¿Sí?", default=True) is True
    assert prompt.text("Texto", "def") == "texto"
    assert prompt.secret("Clave") == "secreto"
    options = (PromptOption("one", "Uno", "primero"), PromptOption("two", "Dos"))
    assert prompt.select("Elige", options) == "two"
    assert prompt.select("Elige", options) == "one"
    captured = capsys.readouterr()
    assert "Opción no válida" in captured.err
    with pytest.raises(ValidationError):
        prompt.select("Nada", ())

    noninteractive = NonInteractivePrompt()
    assert noninteractive.confirm("x", True) is True
    assert noninteractive.confirm("x", False) is False
    assert NonInteractivePrompt(assume_yes=True).confirm("x") is True
    assert noninteractive.text("x", "d") == "d"
    assert noninteractive.select("x", options) == "one"
    assert noninteractive.select("x", options, "two") == "two"
    with pytest.raises(ValidationError):
        noninteractive.select("x", ())
    with pytest.raises(CancelledError):
        noninteractive.secret("token")

    scripted = ScriptedPrompt([True, "", False, "two", "clave"])
    assert scripted.confirm("c") is True
    assert scripted.confirm("d", default=True) is True
    assert scripted.text("b") == "false"
    assert scripted.select("s", options) == "two"
    assert scripted.secret("p") == "clave"
    assert scripted.questions == ["c", "d", "b", "s", "p"]
    with pytest.raises(AssertionError):
        scripted.text("sin respuesta")
    with pytest.raises(ValidationError):
        ScriptedPrompt(["missing"]).select("x", options)

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert isinstance(default_prompt(non_interactive=False), NonInteractivePrompt)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(builtins, "input", lambda _label: "")
    assert isinstance(default_prompt(non_interactive=False), ConsolePrompt)


def test_registry_reference_and_all_completions() -> None:
    specs = command_specs()
    assert specs and all(not item.hidden for item in specs)
    assert command_spec("status").category is CommandCategory.DIAGNOSTICS  # type: ignore[union-attr]
    assert command_spec("install-self").name == "self"  # type: ignore[union-attr]
    assert command_spec("missing") is None
    assert any(item.hidden for item in command_specs(include_hidden=True))
    groups = grouped_commands()
    assert "status" in {item.name for item in groups[CommandCategory.DIAGNOSTICS]}
    reference = render_command_reference((command_spec("status"),))  # type: ignore[arg-type]
    assert "Modifica el sistema: no" in reference
    assert "homelab --json status" in reference
    for shell in ("bash", "zsh", "fish"):
        completion = generate_completion(shell)
        assert "status" in completion and "autocomplete" in completion
    with pytest.raises(ValidationError):
        generate_completion("powershell")


class Manager:
    def __init__(self) -> None:
        self.calls: list[object] = []

    def install(self) -> Path:
        self.calls.append("install")
        return Path("/opt/homelab/current")

    def status(self) -> dict[str, str]:
        self.calls.append("status")
        return {"current": "1.2.3"}

    def rollback(self) -> None:
        self.calls.append("rollback")

    def verify(self) -> None:
        self.calls.append("verify")

    def prune(self, keep: int) -> None:
        self.calls.append(("prune", keep))


class Systemd:
    def __init__(self) -> None:
        self.called = False

    def install_all(self) -> None:
        self.called = True


def test_runtime_use_cases_cover_all_actions() -> None:
    managers: list[Manager] = []
    systemd = Systemd()

    def factory() -> Manager:
        item = Manager()
        managers.append(item)
        return item

    use_case = RuntimeUseCases(factory, lambda: systemd)  # type: ignore[arg-type]
    assert use_case.execute("install").installed_path == Path("/opt/homelab/current")
    assert use_case.execute("update").action == "update"
    assert use_case.execute("status").status == {"current": "1.2.3"}
    assert use_case.execute("rollback").action == "rollback"
    assert use_case.execute("verify").action == "verify"
    assert use_case.execute("prune", keep=7).action == "prune"
    with pytest.raises(ValueError, match="desconocida"):
        use_case.execute("destroy")
    timers = use_case.install_timers()
    assert timers.action == "timers" and systemd.called is True


class FakeCatalogChanges:
    def __init__(self, settings: object) -> None:
        self.settings = settings

    def set_selected(self, settings, *, app_ids, selected):
        return SimpleNamespace(settings=(settings, "selected", app_ids, selected), selected_ids=app_ids)

    def select_indexes(self, settings, *, indexes):
        return SimpleNamespace(settings=(settings, "indexes", indexes), selected_ids=("app",))

    def set_feature(self, settings, *, app_id, feature, enabled):
        return (settings, "feature", app_id, feature, enabled)

    def set_version(self, settings, *, app_id, version):
        return (settings, "version", app_id, version)

    def selected_ids(self, settings):
        return ("selected", str(settings[-1]))


class FakeConfiguration:
    def set_json_path(self, current, *, path, value):
        return current if value == "same" else (current, path, value)


def test_application_and_configuration_sessions_persist_and_reload() -> None:
    saved: list[object] = []
    reloads: list[bool] = []
    original = object()
    apps = ApplicationManagementUseCase(
        FakeCatalogChanges(original),  # type: ignore[arg-type]
        lambda: original,  # type: ignore[arg-type]
        saved.append,  # type: ignore[arg-type]
        lambda: reloads.append(True),
    )
    assert apps.current() is original
    assert apps.set_selected(("a",), selected=True).selected_ids == ("a",)
    assert apps.select_indexes({1, 2}).selected_ids == ("app",)
    assert apps.set_feature("a", "gpu", enabled=True).selected_ids[0] == "selected"
    assert apps.set_version("a", "2").selected_ids[0] == "selected"
    assert len(saved) == 4 and len(reloads) == 4

    validated: list[bool] = []
    session = ConfigurationSessionUseCase(
        FakeConfiguration(),  # type: ignore[arg-type]
        lambda: original,  # type: ignore[arg-type]
        saved.append,  # type: ignore[arg-type]
        lambda: reloads.append(True),
        lambda: validated.append(True),
    )
    assert session.current() is original
    assert session.validate() is True and validated == [True]
    dry = session.set_path(("a",), "value", dry_run=True)
    assert dry.changed is True
    before = len(saved)
    changed = session.set_path(("a",), "value")
    assert changed.changed is True and len(saved) == before + 1
    same = session.set_path(("a",), "same", dry_run=True)
    assert same.changed is False


class StatusStateFake:
    def __init__(self, *, nas_error: bool = False) -> None:
        self.nas_error = nas_error

    def installed_applications(self):
        return (
            InstalledApplication(app_id="healthy", version="1", enabled=True, uses_nas=False, module_schema=4, module_checksum="sum", storage_paths={}, image_lock=(), installed_at="2026-01-01", updated_at="2026-07-25", last_backup="2026-07-25T00:00:00+00:00"),
            InstalledApplication(app_id="bad", version="1", enabled=True, uses_nas=False, module_schema=4, module_checksum="sum", storage_paths={}, image_lock=(), installed_at="2026-01-01", updated_at="2026-07-25", last_backup="invalid"),
            InstalledApplication(app_id="stopped", version="2", enabled=False, uses_nas=False, module_schema=4, module_checksum="sum", storage_paths={}, image_lock=(), installed_at="2026-01-01", updated_at="2026-07-25", last_backup=None),
        )

    def operations(self, *, limit=20, command=None):
        assert limit == 2 and command is None
        return [
            OperationRecord("op1", "apply", "running", "2026-07-26T00:00:00Z", current_app="bad", current_step="deploy"),
            OperationRecord("op2", "backup", "succeeded", "2026-07-25T00:00:00Z"),
        ]

    def nas_record(self):
        if self.nas_error:
            raise OSError("db")
        return NasState(True, "2026-07-26T08:00:00Z", None, ())


class StatusDockerFake:
    def __init__(self, *, info_error: bool = False) -> None:
        self.info_error = info_error

    def info_ok(self):
        if self.info_error:
            raise RuntimeError("docker")
        return True

    def project_running(self, app_dir: Path):
        if app_dir.name == "bad":
            return True
        if app_dir.name == "stopped":
            return False
        return True

    def container_state_models(self, app_dir: Path):
        if app_dir.name == "bad":
            return [SimpleNamespace(health="unhealthy")]
        return [SimpleNamespace(health="healthy"), SimpleNamespace(health="")]


class CatalogStatusFake:
    def get(self, app_id: str):
        if app_id == "bad":
            raise KeyError(app_id)
        return SimpleNamespace(versions=SimpleNamespace(recommended="2"))


def test_status_use_case_happy_and_failure_paths(tmp_path: Path) -> None:
    use_case = StatusUseCase(
        settings=SimpleNamespace(),  # type: ignore[arg-type]
        state=StatusStateFake(),
        docker=StatusDockerFake(),
        catalog=CatalogStatusFake(),
        apps_root=tmp_path,
        validate_configuration=lambda: None,
        runtime_status=lambda: {"current": "1", "previous": "0", "binary": "/bin/homelab"},
        now=lambda: datetime(2026, 7, 26, tzinfo=timezone.utc),
    )
    assert StatusUseCase._parse_time(None) is None
    assert StatusUseCase._parse_time("invalid") is None
    assert StatusUseCase._parse_time("2026-07-26T01:00:00").tzinfo is timezone.utc
    result = use_case.execute(operation_limit=2)
    assert result.configuration_valid and result.docker_available and result.nas_available
    assert result.applications[0].state is ServiceState.RUNNING
    assert result.applications[1].state is ServiceState.ERROR
    assert result.applications[2].state is ServiceState.STOPPED
    assert result.applications[1].target_version == "1"
    assert result.interrupted_operations == ("op1",)
    assert set(result.overdue_backups) == {"bad", "stopped"}
    assert result.ok is False
    rendered = StatusTextPresenter().render(result)
    assert "Aplicaciones instaladas: 3" in rendered
    progress = OperationProgress(completed=5, total=4)
    assert progress.percent == 100
    assert OperationProgress(total=0).percent == 0

    def bad_config() -> None:
        raise ValueError("config")

    broken = StatusUseCase(
        settings=SimpleNamespace(),  # type: ignore[arg-type]
        state=StatusStateFake(nas_error=True),
        docker=StatusDockerFake(info_error=True),
        catalog=CatalogStatusFake(),
        apps_root=tmp_path,
        validate_configuration=bad_config,
        runtime_status=lambda: (_ for _ in ()).throw(OSError("runtime")),
        now=lambda: datetime(2026, 7, 26, tzinfo=timezone.utc),
    ).execute(operation_limit=2)
    assert broken.configuration_valid is False
    assert broken.docker_available is False
    assert broken.nas_available is False
    assert broken.runtime["current"] == "no disponible"
    assert len(broken.warnings) >= 4
