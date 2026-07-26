from __future__ import annotations

import argparse
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands import development, interactive
from homelab.errors import CommandError, ValidationError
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
    for name in (
        "cmd_doctor",
        "detect_network",
        "cmd_storage",
        "configure_backup",
        "cmd_apps",
        "cmd_versions",
        "configure_domains",
        "cmd_plan",
        "cmd_apply",
        "cmd_timers",
    ):
        monkeypatch.setattr(interactive, name, lambda *_args, _name=name, **_kwargs: calls.append(_name))
    answers = iter([True, True, True, True])
    monkeypatch.setattr(interactive, "confirm", lambda *_args, **_kwargs: next(answers))
    interactive.cmd_guided(rt, argparse.Namespace())
    assert calls == [
        "cmd_doctor",
        "detect_network",
        "cmd_storage",
        "configure_backup",
        "cmd_apps",
        "cmd_versions",
        "configure_domains",
        "cmd_plan",
        "cmd_apply",
        "cmd_timers",
    ]


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        ("1", "cmd_doctor"),
        ("3", "cmd_storage"),
        ("4", "cmd_apps"),
        ("5", "cmd_versions"),
        ("6", "cmd_domains"),
        ("7", "cmd_plan"),
        ("8", "cmd_apply"),
        ("9", "cmd_start"),
        ("10", "cmd_stop"),
        ("11", "cmd_pull"),
        ("12", "cmd_backup"),
        ("13", "cmd_timers"),
        ("14", "cmd_doctor"),
        ("15", "cmd_catalog"),
        ("16", "configure_backup"),
        ("18", "cmd_self"),
        ("A", "cmd_guided"),
    ],
)
def test_main_menu_dispatches_each_action(
    tmp_path: Path, monkeypatch, choice: str, expected: str
) -> None:
    rt = menu_runtime(tmp_path)
    calls: list[str] = []
    names = {
        "cmd_doctor",
        "cmd_storage",
        "cmd_apps",
        "cmd_versions",
        "cmd_domains",
        "cmd_plan",
        "cmd_apply",
        "cmd_start",
        "cmd_stop",
        "cmd_pull",
        "cmd_backup",
        "cmd_timers",
        "cmd_catalog",
        "configure_backup",
        "cmd_self",
        "cmd_guided",
    }
    for name in names:
        monkeypatch.setattr(
            interactive,
            name,
            lambda *_args, _name=name, **_kwargs: calls.append(_name),
        )
    values = iter([choice, "Q"])
    monkeypatch.setattr("builtins.input", lambda _label="": next(values))
    monkeypatch.setattr(interactive.sys.stdin, "isatty", lambda: False)
    assert interactive.main_menu(rt) == 0
    assert expected in calls


def test_main_menu_restore_invalid_and_error_paths(tmp_path: Path, monkeypatch) -> None:
    rt = menu_runtime(tmp_path)
    restored: list[tuple[str, str]] = []
    monkeypatch.setattr(
        interactive,
        "cmd_restore",
        lambda _runtime, values: restored.append((values.app_id, values.source)),
    )
    values = iter(["17", "demo", "/backup", "?", "Q"])
    monkeypatch.setattr("builtins.input", lambda _label="": next(values))
    monkeypatch.setattr(interactive.sys.stdin, "isatty", lambda: False)
    interactive.main_menu(rt)
    assert restored == [("demo", "/backup")]
    assert ("warning", "Opción no válida") in rt.ui.messages

    monkeypatch.setattr(interactive, "cmd_plan", lambda *_args: (_ for _ in ()).throw(CommandError("fallo")))
    values = iter(["7", "Q"])
    monkeypatch.setattr("builtins.input", lambda _label="": next(values))
    interactive.main_menu(rt)
    assert ("error", "fallo") in rt.ui.messages
