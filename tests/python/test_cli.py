from __future__ import annotations

import json
from pathlib import Path

from homelab import cli

ROOT = Path(__file__).resolve().parents[2]


def prepare(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOMELAB_ROOT", str(ROOT))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / ".cache"))
    monkeypatch.setenv("HOMELAB_CREDENTIALS_FILE", str(tmp_path / "credenciales.txt"))
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000)


def test_catalog_and_plan_clean_home(tmp_path: Path, monkeypatch, capsys) -> None:
    prepare(tmp_path, monkeypatch)
    assert cli.main(["--json", "catalog"]) == 0
    catalog = json.loads(capsys.readouterr().out)
    assert len(catalog) == 8
    assert cli.main(["--json", "plan"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["applications"] == []


def test_doctor_warning_exit_code(tmp_path: Path, monkeypatch, capsys) -> None:
    prepare(tmp_path, monkeypatch)
    code = cli.main(["doctor", "preflight"])
    capsys.readouterr()
    assert code in {0, 2}
