from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands import interactive
from homelab.errors import ConfigurationError, ValidationError
from homelab.prompts import ScriptedPrompt


class RecordingUi:
    def __init__(self) -> None:
        self.messages: list[tuple[str, object]] = []

    def __getattr__(self, name: str):
        def record(*args, **kwargs):
            self.messages.append((name, (args, kwargs)))
        return record

    def print(self, message: str) -> None:
        self.messages.append(("print", message))

    def info(self, message: str) -> None:
        self.messages.append(("info", message))

    def ok(self, message: str) -> None:
        self.messages.append(("ok", message))

    def warning(self, message: str) -> None:
        self.messages.append(("warning", message))

    def error(self, message: str) -> None:
        self.messages.append(("error", message))

    def header(self, message: str) -> None:
        self.messages.append(("header", message))

    def table(self, headers, rows) -> None:
        self.messages.append(("table", (tuple(headers), tuple(rows))))

    def json(self, value) -> None:
        self.messages.append(("json", value))


class AppSettings:
    def __init__(self, *, selected: bool = True, features=(), version="1.0") -> None:
        self.selected = selected
        self.features = tuple(features)
        self.version = version


class Settings:
    def __init__(self) -> None:
        self.items = {
            "demo": AppSettings(features=("tls",), version="1.0"),
            "other": AppSettings(selected=False, version="2.0"),
        }

    def application(self, app_id: str) -> AppSettings:
        return self.items[app_id]


class Catalog:
    def __init__(self) -> None:
        self.demo = SimpleNamespace(
            id="demo",
            name="Demo",
            order=1,
            description="Aplicación de prueba",
            category="tools",
            status="active",
            versions=SimpleNamespace(recommended="1.1"),
            security=SimpleNamespace(optional_features=("tls", "auth")),
        )
        self.other = SimpleNamespace(
            id="other",
            name="Other",
            order=2,
            description="Otra aplicación",
            category="media",
            status="experimental",
            versions=SimpleNamespace(recommended="2.1"),
            security=SimpleNamespace(optional_features=()),
        )
        self.modules = {"demo": self.demo, "other": self.other}

    def active(self):
        return self.modules

    def get(self, app_id: str):
        return self.modules[app_id]


class Calls:
    def __init__(self) -> None:
        self.values: list[tuple[str, object]] = []

    def add(self, name: str, value=None):
        self.values.append((name, value))


class FakeApplication:
    def __init__(self, calls: Calls) -> None:
        self.calls = calls
        self.status = SimpleNamespace(execute=self.status_execute)
        self.doctor = SimpleNamespace(execute=self.doctor_execute)
        self.applications = SimpleNamespace(
            select_indexes=self.select_indexes,
            set_feature=self.set_feature,
            set_version=self.set_version,
        )
        self.catalog = SimpleNamespace(selected_ids=lambda _settings: ("demo",))
        self.domains = SimpleNamespace(execute=self.domains_execute)
        self.plan = SimpleNamespace(execute=self.plan_execute)
        self.apply = SimpleNamespace(execute=self.apply_execute)
        self.lifecycle = SimpleNamespace(
            pull=self.pull,
            start=self.start,
            stop=self.stop,
            backup_apps=self.backup_apps,
            restore=self.restore,
        )
        self.runtime = SimpleNamespace(
            install_timers=self.install_timers,
            execute=self.runtime_execute,
        )
        self.operations = SimpleNamespace(execute=self.operations_execute)
        self.configuration_session = SimpleNamespace(validate=self.validate)

    def status_execute(self):
        self.calls.add("status")
        return SimpleNamespace(
            configuration_valid=True,
            docker_available=False,
            nas_available=True,
            applications=("demo",),
            overdue_backups=("demo",),
            warnings=("aviso",),
        )

    def doctor_execute(self, request):
        self.calls.add("doctor", request.preflight)
        return SimpleNamespace(
            findings=(
                SimpleNamespace(level="ok", name="Docker", detail="correcto"),
                SimpleNamespace(level="warning", name="NAS", detail=""),
            ),
            errors=0,
            warnings=1,
        )

    def select_indexes(self, indexes):
        self.calls.add("select", indexes)
        return SimpleNamespace(selected_ids=("demo",) if indexes else ())

    def set_feature(self, app_id, feature, *, enabled):
        self.calls.add("feature", (app_id, feature, enabled))

    def set_version(self, app_id, version):
        self.calls.add("version", (app_id, version))

    def domains_execute(self):
        applied = not any(name == "domains-off" for name, _ in self.calls.values)
        self.calls.add("domains")
        return SimpleNamespace(applied=applied)

    def plan_execute(self, request):
        self.calls.add("plan", request)
        return SimpleNamespace(plan="PLAN", data={"plan": True})

    def apply_execute(self, request):
        self.calls.add("apply", request.plan)
        return SimpleNamespace(operation_id="op-1")

    def pull(self):
        self.calls.add("pull")
        return ("demo",)

    def start(self):
        self.calls.add("start")
        return SimpleNamespace(started=("demo",), skipped_nas=("other",))

    def stop(self):
        self.calls.add("stop")
        return ("demo",)

    def backup_apps(self, app_id):
        self.calls.add("backup", app_id)
        return SimpleNamespace(backups=("b1", "b2"))

    def restore(self, app_id, source, *, verify_only):
        self.calls.add("restore", (app_id, source, verify_only))

    def install_timers(self):
        self.calls.add("timers")
        return SimpleNamespace(installed_path="/opt/homelab")

    def runtime_execute(self, action, *, keep):
        self.calls.add("runtime", (action, keep))
        status = {"actual": "/opt/current"} if action == "status" else None
        return SimpleNamespace(status=status)

    def operations_execute(self, request):
        self.calls.add("operations", request.action)
        record = SimpleNamespace(
            operation_id="op-1",
            command="apply",
            status="done",
            started_at="now",
            current_app=None,
            current_step=None,
        )
        return SimpleNamespace(records=(record,))

    def validate(self):
        self.calls.add("validate")


def runtime(tmp_path: Path, *, with_application: bool = True, non_interactive: bool = False):
    calls = Calls()
    value = SimpleNamespace(
        ui=RecordingUi(),
        context=SimpleNamespace(
            source_root=tmp_path,
            non_interactive=non_interactive,
            paths=SimpleNamespace(state_dir=tmp_path / "state"),
        ),
        runner=SimpleNamespace(run=lambda *args, **kwargs: calls.add("runner", (args, kwargs))),
        settings=Settings(),
        catalog=Catalog(),
        state=SimpleNamespace(
            installed_applications=lambda: (SimpleNamespace(app_id="demo", version="1.0"),)
        ),
    )
    if with_application:
        value.application = FakeApplication(calls)
    return value, calls


def test_helpers_state_prompt_and_missing_application(tmp_path: Path) -> None:
    state = interactive.GuidedState(("uno",))
    assert state.to_mapping() == {"schema_version": 1, "completed": ["uno"]}

    rt, _ = runtime(tmp_path)
    configured = ScriptedPrompt([])
    rt.prompt = configured
    assert interactive._prompt(rt) is configured
    del rt.prompt
    assert isinstance(interactive._prompt(rt), interactive.ConsolePrompt)

    missing, _ = runtime(tmp_path, with_application=False)
    with pytest.raises(ConfigurationError, match="fachada"):
        _ = interactive.InteractiveActions(missing, ScriptedPrompt([])).application


def test_status_doctor_and_basic_system_actions(tmp_path: Path, monkeypatch) -> None:
    rt, calls = runtime(tmp_path)
    actions = interactive.InteractiveActions(rt, ScriptedPrompt([]))
    actions.status()
    actions.doctor(preflight=True)
    monkeypatch.setattr(interactive, "ensure_admin", lambda runtime, port: calls.add("admin", port))
    monkeypatch.setattr(interactive, "detect_network", lambda runtime: calls.add("detect"))
    monkeypatch.setattr(interactive, "configure_storage", lambda runtime, port: calls.add("storage"))
    monkeypatch.setattr(interactive, "configure_backup", lambda runtime, port: calls.add("backup-config"))
    actions.administration()
    actions.network()
    actions.nas()
    actions.storage()
    actions.backup_configuration()
    assert ("doctor", True) in calls.values
    assert any(kind == "warning" for kind, _ in rt.ui.messages)
    assert sum(name == "runner" for name, _ in calls.values) == 2


def test_applications_all_selection_paths(tmp_path: Path) -> None:
    noninteractive, _ = runtime(tmp_path, non_interactive=True)
    with pytest.raises(ConfigurationError, match="terminal"):
        interactive.InteractiveActions(noninteractive, ScriptedPrompt([])).applications()

    rt, calls = runtime(tmp_path)
    interactive.InteractiveActions(rt, ScriptedPrompt([""])).applications()
    assert not any(name == "select" for name, _ in calls.values)

    interactive.InteractiveActions(rt, ScriptedPrompt(["A"])).applications()
    assert any(name == "select" for name, _ in calls.values)
    interactive.InteractiveActions(rt, ScriptedPrompt(["N"])).applications()
    assert ("select", set()) in calls.values


def test_features_versions_and_domains(tmp_path: Path, monkeypatch) -> None:
    rt, calls = runtime(tmp_path)
    actions = interactive.InteractiveActions(rt, ScriptedPrompt([False, True]))
    actions.optional_features()
    assert ("feature", ("demo", "tls", False)) in calls.values
    assert ("feature", ("demo", "auth", True)) in calls.values

    monkeypatch.setattr(interactive, "latest_for", lambda _rt, app_id: f"latest-{app_id}")
    for answer, expected in [("", None), ("R", "1.1"), ("L", "latest-demo"), ("9.9", "9.9")]:
        before = len(calls.values)
        interactive.InteractiveActions(rt, ScriptedPrompt([answer])).versions()
        matches = [value for name, value in calls.values[before:] if name == "version"]
        assert matches == ([] if expected is None else [("demo", expected)])

    monkeypatch.setattr(interactive, "configure_domains", lambda runtime, port: calls.add("configure-domains"))
    actions = interactive.InteractiveActions(rt, ScriptedPrompt([]))
    actions.domains(configure=True)
    calls.add("domains-off")
    actions.domains(configure=False)
    assert ("configure-domains", None) in calls.values


def test_plan_apply_lifecycle_backup_and_restore(tmp_path: Path) -> None:
    rt, calls = runtime(tmp_path)
    actions = interactive.InteractiveActions(rt, ScriptedPrompt([]))
    assert actions.plan() == "PLAN"
    actions.apply()
    actions.last_plan = None
    actions.apply()
    actions.pull()
    actions.start()
    actions.stop()

    interactive.InteractiveActions(rt, ScriptedPrompt([""])).backup()
    interactive.InteractiveActions(rt, ScriptedPrompt(["demo"])).backup()

    with pytest.raises(ValidationError, match="aplicación y origen"):
        interactive.InteractiveActions(rt, ScriptedPrompt(["", "/x"])).restore()
    interactive.InteractiveActions(rt, ScriptedPrompt(["demo", "/x", False, False])).restore()
    assert not any(name == "restore" and value == ("demo", "/x", False) for name, value in calls.values)
    interactive.InteractiveActions(rt, ScriptedPrompt(["demo", "/x", True])).restore()
    interactive.InteractiveActions(rt, ScriptedPrompt(["demo", "/x", False, True])).restore()
    assert ("restore", ("demo", "/x", True)) in calls.values
    assert ("restore", ("demo", "/x", False)) in calls.values


def test_timers_runtime_operations_catalog_configuration(tmp_path: Path) -> None:
    rt, calls = runtime(tmp_path)
    interactive.InteractiveActions(rt, ScriptedPrompt([])).timers()
    interactive.InteractiveActions(rt, ScriptedPrompt(["status"])).runtime_action()
    interactive.InteractiveActions(rt, ScriptedPrompt(["install"])).runtime_action()
    interactive.InteractiveActions(rt, ScriptedPrompt(["prune", "4"])).runtime_action()
    with pytest.raises(ValidationError, match="entero"):
        interactive.InteractiveActions(rt, ScriptedPrompt(["prune", "x"])).runtime_action()
    actions = interactive.InteractiveActions(rt, ScriptedPrompt([]))
    actions.operations()
    actions.catalog()
    actions.configuration()
    assert ("runtime", ("prune", 4)) in calls.values
    assert ("validate", None) in calls.values


def test_guided_state_loading_saving_resume_reset_and_command(tmp_path: Path, monkeypatch) -> None:
    rt, _ = runtime(tmp_path)
    state_dir = rt.context.paths.state_dir
    state_dir.mkdir()
    state_path = state_dir / "guided-installation.json"

    state_path.write_text("{", encoding="utf-8")
    assert interactive.GuidedInstaller(rt, ScriptedPrompt([])).completed == []
    state_path.write_text(json.dumps(["x"]), encoding="utf-8")
    assert interactive.GuidedInstaller(rt, ScriptedPrompt([])).completed == []
    state_path.write_text(json.dumps({"completed": "x"}), encoding="utf-8")
    assert interactive.GuidedInstaller(rt, ScriptedPrompt([])).completed == []
    state_path.write_text(json.dumps({"completed": ["uno", 2]}), encoding="utf-8")
    installer = interactive.GuidedInstaller(rt, ScriptedPrompt([]))
    assert installer.completed == ["uno", "2"]
    installer._save()
    assert json.loads(state_path.read_text())["completed"] == ["uno", "2"]

    calls: list[str] = []
    installer.completed = [interactive.GuidedStep.INITIAL_DIAGNOSIS.value]
    installer._execute(interactive.GuidedStep.INITIAL_DIAGNOSIS, lambda: calls.append("bad"))
    assert calls == []

    # Reset an incomplete run, execute all steps with optional actions declined,
    # and remove the state file at completion.
    for name in ("doctor", "administration", "storage", "applications", "optional_features", "versions", "domains", "plan"):
        if name == "doctor":
            monkeypatch.setattr(interactive.InteractiveActions, name, lambda self, *, preflight: calls.append(f"doctor:{preflight}"))
        elif name == "domains":
            monkeypatch.setattr(interactive.InteractiveActions, name, lambda self, *, configure: calls.append("domains"))
        else:
            monkeypatch.setattr(interactive.InteractiveActions, name, lambda self, _name=name: calls.append(_name))
    monkeypatch.setattr(interactive.InteractiveActions, "network", lambda self: calls.append("network"))
    monkeypatch.setattr(interactive.InteractiveActions, "backup_configuration", lambda self: calls.append("backup-config"))
    monkeypatch.setattr(interactive.InteractiveActions, "apply", lambda self: calls.append("apply"))
    monkeypatch.setattr(interactive.InteractiveActions, "timers", lambda self: calls.append("timers"))
    state_path.write_text(json.dumps({"completed": ["viejo"]}), encoding="utf-8")
    port = ScriptedPrompt([False, False, False, False, False])
    assert interactive.GuidedInstaller(rt, port).run() == 0
    assert not state_path.exists()
    assert "network" not in calls and "backup-config" not in calls and "apply" not in calls and "timers" not in calls

    monkeypatch.setattr(interactive.GuidedInstaller, "run", lambda self: 7)
    assert interactive.cmd_guided(rt, object()) == 7


def test_menu_fallback_category_invalid_pause_and_actions(tmp_path: Path, monkeypatch) -> None:
    unknown = interactive.MenuAction("x", "does-not-exist", "Fallback", lambda _a: None)
    assert unknown.category == "otras"
    assert unknown.description == "Fallback"

    rt, _ = runtime(tmp_path)
    actions = interactive.InteractiveActions(rt, ScriptedPrompt([]))
    port = ScriptedPrompt(["9", "V"])
    interactive._category_menu(rt, port, actions, "diagnóstico")
    assert ("warning", "Opción no válida") in rt.ui.messages

    called: list[str] = []
    monkeypatch.setattr(interactive.InteractiveActions, "status", lambda self: called.append("status"))
    monkeypatch.setattr(interactive.sys.stdin, "isatty", lambda: True)
    assert interactive.main_menu(rt, ScriptedPrompt(["19", "", "Q"])) == 0
    assert called == ["status"]


def test_interactive_remaining_branch_outcomes(tmp_path: Path, monkeypatch) -> None:
    rt, _ = runtime(tmp_path)
    # Both feature answers match the current state, so no mutation occurs.
    interactive.InteractiveActions(rt, ScriptedPrompt([True, False])).optional_features()

    rt.application.lifecycle.start = lambda: SimpleNamespace(started=(), skipped_nas=())
    interactive.InteractiveActions(rt, ScriptedPrompt([])).start()

    # An incomplete run can also be reset when persistence is unavailable.
    rt.context.paths = None
    installer = interactive.GuidedInstaller(rt, ScriptedPrompt([False, False, False, False, False]))
    installer.completed = ["anterior"]
    for name in ("doctor", "administration", "storage", "applications", "optional_features", "versions", "domains", "plan"):
        if name == "doctor":
            monkeypatch.setattr(interactive.InteractiveActions, name, lambda self, *, preflight: None)
        elif name == "domains":
            monkeypatch.setattr(interactive.InteractiveActions, name, lambda self, *, configure: None)
        else:
            monkeypatch.setattr(interactive.InteractiveActions, name, lambda self: None)
    assert installer.run() == 0
