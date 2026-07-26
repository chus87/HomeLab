from __future__ import annotations

import argparse
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands import development, interactive
from homelab.errors import CommandError, ValidationError
from homelab.prompts import ScriptedPrompt
from homelab.runner import CommandResult


class Runner:
    fail = False
    instances: list["Runner"] = []

    def __init__(self, *, dry_run: bool = False) -> None:
        self.dry_run = dry_run
        self.commands: list[tuple[str, ...]] = []
        Runner.instances.append(self)

    def run(self, command, **_kwargs):
        values = tuple(str(item) for item in command)
        self.commands.append(values)
        if Runner.fail:
            raise CommandError("fallo de scaffold")
        return CommandResult(values, 7 if "validate.sh" in values[0] else 0, "", "", 0.0)


def args(**values):
    defaults = {
        "suite": "all",
        "app_id": "demo",
        "mode": "local",
        "template": "basic",
        "name": None,
        "description": None,
        "category": None,
        "homepage": None,
        "image": None,
        "repository": None,
        "provider": None,
        "recommended": None,
        "port": None,
    }
    defaults.update(values)
    return argparse.Namespace(**defaults)


def context(root: Path):
    return SimpleNamespace(source_root=root, dry_run=False)


def test_development_dispatch_and_scaffold_cleanup(tmp_path: Path, monkeypatch) -> None:
    Runner.instances.clear()
    Runner.fail = False
    monkeypatch.setattr(development, "CommandRunner", Runner)
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "tools").mkdir()
    template = root / "templates" / "apps" / "basic"
    (template / "hooks").mkdir(parents=True)
    hook = template / "hooks" / "configure.sh"
    hook.write_text("#!/bin/sh\n", encoding="utf-8")

    assert development.run_development_command(context(root), "validate", args()) == 7
    assert development.run_development_command(context(root), "validate-app", args()) == 0
    assert development.run_development_command(context(root), "test-app", args()) == 0
    assert development.run_development_command(context(root), "docs", args()) == 0

    scaffold_args = args(
        name="Demo",
        description="Descripción",
        category="tools",
        homepage="https://example.test",
        image="example/demo",
        repository="org/repo",
        provider="github",
        recommended="1.0",
        port=8080,
    )
    assert development.run_development_command(context(root), "scaffold", scaffold_args) == 0
    target = root / "apps" / "demo"
    assert target.is_dir()
    assert (target / "hooks" / "configure.sh").stat().st_mode & 0o111
    command = Runner.instances[-1].commands[-1]
    assert "--name" in command and "--port" in command and "8080" in command

    with pytest.raises(ValidationError, match="Ya existe"):
        development.run_development_command(context(root), "scaffold", scaffold_args)
    with pytest.raises(ValidationError, match="Plantilla desconocida"):
        development.run_development_command(
            context(root), "scaffold", args(app_id="missing", template="none")
        )

    Runner.fail = True
    with pytest.raises(CommandError, match="fallo de scaffold"):
        development.run_development_command(
            context(root), "scaffold", args(app_id="failed", template="basic")
        )
    assert not (root / "apps" / "failed").exists()
    Runner.fail = False

    with pytest.raises(ValidationError, match="desconocido"):
        development.run_development_command(context(root), "unknown", args())


class Ui:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def header(self, message: str) -> None:
        self.messages.append(("header", message))

    def print(self, message: str) -> None:
        self.messages.append(("print", message))

    def warning(self, message: str) -> None:
        self.messages.append(("warning", message))

    def error(self, message: str) -> None:
        self.messages.append(("error", message))


def menu_runtime(tmp_path: Path):
    return SimpleNamespace(
        ui=Ui(),
        context=SimpleNamespace(source_root=tmp_path),
        runner=SimpleNamespace(run=lambda *_args, **_kwargs: None),
    )


def test_guided_installation_orchestrates_selected_steps(tmp_path: Path, monkeypatch) -> None:
    rt = menu_runtime(tmp_path)
    calls: list[str] = []
    methods = (
        "doctor",
        "administration",
        "network",
        "storage",
        "backup_configuration",
        "applications",
        "optional_features",
        "versions",
        "domains",
        "plan",
        "apply",
        "timers",
    )
    for name in methods:
        if name == "doctor":
            monkeypatch.setattr(
                interactive.InteractiveActions,
                name,
                lambda _self, *, preflight, _name=name: calls.append(
                    f"{_name}:{'preflight' if preflight else 'full'}"
                ),
            )
        elif name == "domains":
            monkeypatch.setattr(
                interactive.InteractiveActions,
                name,
                lambda _self, *, configure, _name=name: calls.append(_name),
            )
        else:
            monkeypatch.setattr(
                interactive.InteractiveActions,
                name,
                lambda _self, _name=name: calls.append(_name),
            )
    port = ScriptedPrompt([True, True, True, True])
    interactive.GuidedInstaller(rt, port).run()
    assert calls == [
        "doctor:preflight",
        "administration",
        "network",
        "storage",
        "backup_configuration",
        "applications",
        "optional_features",
        "versions",
        "domains",
        "plan",
        "apply",
        "timers",
        "doctor:full",
    ]


@pytest.mark.parametrize(
    ("choice", "method"),
    [
        ("1", "doctor"),
        ("3", "storage"),
        ("4", "applications"),
        ("5", "versions"),
        ("6", "domains"),
        ("7", "plan"),
        ("8", "apply"),
        ("9", "start"),
        ("10", "stop"),
        ("11", "pull"),
        ("12", "backup"),
        ("13", "timers"),
        ("14", "doctor"),
        ("15", "catalog"),
        ("16", "backup_configuration"),
        ("18", "runtime_action"),
        ("19", "status"),
        ("20", "operations"),
        ("21", "configuration"),
        ("22", "nas"),
    ],
)
def test_main_menu_dispatches_each_legacy_action(
    tmp_path: Path, monkeypatch, choice: str, method: str
) -> None:
    rt = menu_runtime(tmp_path)
    calls: list[str] = []

    def record(name):
        def action(_self, *args, **kwargs):
            calls.append(name)
        return action

    monkeypatch.setattr(interactive.InteractiveActions, method, record(method))
    port = ScriptedPrompt([choice, "Q"])
    assert interactive.main_menu(rt, port) == 0
    assert calls == [method]


def test_main_menu_guided_categories_invalid_and_errors(tmp_path: Path, monkeypatch) -> None:
    rt = menu_runtime(tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(
        interactive.GuidedInstaller,
        "run",
        lambda _self: calls.append("guided") or 0,
    )
    port = ScriptedPrompt(["A", "?", "Q"])
    assert interactive.main_menu(rt, port) == 0
    assert calls == ["guided"]
    assert ("warning", "Opción no válida") in rt.ui.messages

    def fail(_self):
        raise CommandError("fallo")

    monkeypatch.setattr(interactive.InteractiveActions, "plan", fail)
    port = ScriptedPrompt(["7", "Q"])
    interactive.main_menu(rt, port)
    assert ("error", "fallo") in rt.ui.messages


def test_main_menu_category_navigation_and_restore_validation(tmp_path: Path, monkeypatch) -> None:
    rt = menu_runtime(tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(
        interactive.InteractiveActions,
        "doctor",
        lambda _self, *, preflight: calls.append("doctor"),
    )
    # First category is interfaces/installation ordering-dependent; select the
    # diagnostics category by deriving its actual index.
    categories = tuple(dict.fromkeys(item.category for item in interactive._MENU_ACTIONS))
    index = categories.index("diagnóstico") + 1
    port = ScriptedPrompt([f"C{index}", "1", "V", "Q"])
    interactive.main_menu(rt, port)
    assert calls == ["doctor"]

    actions = interactive.InteractiveActions(rt, ScriptedPrompt(["", "/backup"]))
    with pytest.raises(ValidationError, match="aplicación y origen"):
        actions.restore()

