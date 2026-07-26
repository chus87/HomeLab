from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.errors import CommandError
from homelab.runner import CommandResult
from homelab.self_runtime import RuntimeManager


class Runner:
    def __init__(self, links: dict[str, str] | None = None) -> None:
        self.links = links or {}
        self.commands: list[tuple[str, ...]] = []

    def run(self, command, **_kwargs):
        cmd = tuple(str(item) for item in command)
        self.commands.append(cmd)
        if cmd[:2] == ("readlink", "-f"):
            return CommandResult(cmd, 0, self.links.get(cmd[2], ""), "", 0.0)
        return CommandResult(cmd, 0, "", "", 0.0)


def source(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    root.mkdir(parents=True)
    (root / "VERSION").write_text("4.0.0\n", encoding="utf-8")
    (root / "homelab").write_text("#!/bin/sh\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    return root


def manager(tmp_path: Path, runner: Runner | None = None) -> RuntimeManager:
    return RuntimeManager(
        SimpleNamespace(source_root=source(tmp_path)),
        runner or Runner(),
        base=tmp_path / "opt" / "homelab",
        binary=tmp_path / "usr" / "bin" / "homelab",
    )


def test_layout_and_release_path_reject_unsafe_locations(tmp_path: Path) -> None:
    context = SimpleNamespace(source_root=source(tmp_path))
    with pytest.raises(CommandError, match="Ruta base"):
        RuntimeManager(context, Runner(), base=Path("/tmp"), binary=tmp_path / "usr/bin/homelab")
    with pytest.raises(CommandError, match="Ruta del binario"):
        RuntimeManager(context, Runner(), base=tmp_path / "opt/homelab", binary=Path("/bin"))
    with pytest.raises(CommandError, match="dentro del runtime"):
        RuntimeManager(
            context,
            Runner(),
            base=tmp_path / "opt/homelab",
            binary=tmp_path / "opt/homelab/bin/homelab",
        )

    base_target = tmp_path / "real-base"
    base_target.mkdir()
    base_link = tmp_path / "opt" / "homelab"
    base_link.parent.mkdir()
    base_link.symlink_to(base_target, target_is_directory=True)
    with pytest.raises(CommandError, match="enlace simbólico"):
        RuntimeManager(context, Runner(), base=base_link, binary=tmp_path / "usr/bin/homelab")

    item = manager(tmp_path / "valid")
    releases = item.base / "releases"
    with pytest.raises(CommandError, match="fuera"):
        item._release_path(tmp_path / "outside")
    with pytest.raises(CommandError, match="temporal"):
        item._release_path(releases / ".staged")
    assert item._release_path(releases / ".staged", allow_staged=True).name == ".staged"


def test_release_id_status_and_safe_remove(tmp_path: Path) -> None:
    runner = Runner()
    item = manager(tmp_path, runner)
    first = item.release_id()
    assert first.startswith("4.0.0-")
    (item.context.source_root / "dist").mkdir()
    (item.context.source_root / "dist" / "ignored").write_text("change", encoding="utf-8")
    assert item.release_id() == first
    (item.context.source_root / "src" / "main.py").write_text("changed\n", encoding="utf-8")
    assert item.release_id() != first

    runner.links = {
        str(item.base / "current"): "/release/current\n",
        str(item.base / "previous"): "",
    }
    assert item.status() == {
        "current": "/release/current",
        "previous": "no disponible",
        "binary": str(item.binary),
    }
    release = item.base / "releases" / "old"
    item._safe_remove_release(release)
    assert runner.commands[-1] == ("sudo", "rm", "-rf", "--", str(release))


def test_install_existing_and_new_release_paths(tmp_path: Path, monkeypatch) -> None:
    runner = Runner()
    item = manager(tmp_path, runner)
    monkeypatch.setattr(item, "release_id", lambda: "4.0.0-fixed")
    monkeypatch.setattr(item, "verify", lambda: None)
    target = item.base / "releases" / "4.0.0-fixed"
    target.mkdir(parents=True)
    assert item.install() == target
    assert ("sudo", "ln", "-sfn", str(target), str(item.base / "current.new")) in runner.commands
    assert runner.commands[-1] == (
        "sudo",
        "ln",
        "-sfn",
        str(item.base / "current/homelab"),
        str(item.binary),
    )

    runner = Runner()
    item = manager(tmp_path / "new", runner)
    monkeypatch.setattr(item, "release_id", lambda: "4.0.0-new")
    monkeypatch.setattr(item, "verify", lambda: None)
    target = item.install()
    assert target.name == "4.0.0-new"
    assert any(command[:3] == ("sudo", "python3", "-m") for command in runner.commands)
    assert any(command[:3] == ("sudo", "cp", "-a") for command in runner.commands)


def test_install_preserves_previous_release(tmp_path: Path, monkeypatch) -> None:
    runner = Runner()
    item = manager(tmp_path, runner)
    monkeypatch.setattr(item, "release_id", lambda: "new")
    monkeypatch.setattr(item, "verify", lambda: None)
    target = item.base / "releases" / "new"
    old = item.base / "releases" / "old"
    target.mkdir(parents=True)
    old.mkdir(parents=True)
    runner.links[str(item.base / "current")] = str(old)
    item.install()
    assert ("sudo", "ln", "-sfn", str(old), str(item.base / "previous.new")) in runner.commands


def test_rollback_verify_and_prune(tmp_path: Path, monkeypatch) -> None:
    runner = Runner()
    item = manager(tmp_path, runner)
    current = item.base / "releases" / "current-release"
    previous = item.base / "releases" / "previous-release"
    current.mkdir(parents=True)
    previous.mkdir(parents=True)

    with pytest.raises(CommandError, match="No hay runtime anterior"):
        item.rollback()
    runner.links = {
        str(item.base / "current"): str(current),
        str(item.base / "previous"): str(previous),
    }
    monkeypatch.setattr(item, "verify", lambda: None)
    item.rollback()
    assert ("sudo", "ln", "-sfn", str(previous), str(item.base / "current.new")) in runner.commands
    assert ("sudo", "ln", "-sfn", str(current), str(item.base / "previous.new")) in runner.commands

    verifier = manager(tmp_path / "verify")
    with pytest.raises(CommandError, match="Runtime incompleto"):
        verifier.verify()
    executable = verifier.base / "current" / "homelab"
    python = verifier.base / "current" / "venv" / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    verifier.verify()
    assert verifier.runner.commands[-1] == (
        str(executable),
        "--non-interactive",
        "catalog",
    )

    pruner = manager(tmp_path / "prune")
    releases = pruner.base / "releases"
    protected = releases / "protected"
    old1 = releases / "old1"
    old2 = releases / "old2"
    hidden = releases / ".staged"
    for path in (protected, old1, old2, hidden):
        path.mkdir(parents=True)
    runner = pruner.runner
    runner.links = {
        str(pruner.base / "current"): str(protected),
        str(pruner.base / "previous"): "",
    }
    removed: list[Path] = []
    monkeypatch.setattr(pruner, "_safe_remove_release", lambda path, **_kwargs: removed.append(path))
    pruner.prune(keep=1)
    assert protected not in removed and hidden not in removed
    assert set(removed) == {old1, old2}
