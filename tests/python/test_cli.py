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


def _json_call(capsys, argv: list[str]) -> tuple[int, dict[str, object]]:
    code = cli.main(["--json", *argv])
    output = capsys.readouterr()
    assert output.err == ""
    parsed = json.loads(output.out)
    assert isinstance(parsed, dict)
    assert set(parsed) in ({"ok", "data", "warnings", "meta"}, {"ok", "error", "warnings", "meta"})
    return code, parsed


def test_catalog_and_plan_clean_home(tmp_path: Path, monkeypatch, capsys) -> None:
    prepare(tmp_path, monkeypatch)
    code, catalog = _json_call(capsys, ["catalog"])
    assert code == 0
    assert catalog["ok"] is True
    assert len(catalog["data"]) == 8  # type: ignore[arg-type]

    code, plan = _json_call(capsys, ["plan"])
    assert code == 0
    assert plan["ok"] is True
    assert plan["data"]["applications"] == []  # type: ignore[index]


def test_structured_commands_emit_one_valid_document(tmp_path: Path, monkeypatch, capsys) -> None:
    prepare(tmp_path, monkeypatch)
    for arguments in (
        [],
        ["config", "list"],
        ["config", "validate"],
        ["autocomplete", "bash"],
        ["status"],
    ):
        _code, payload = _json_call(capsys, list(arguments))
        assert isinstance(payload["warnings"], list)
        assert isinstance(payload["meta"], dict)


def test_structured_errors_are_valid_and_symbolic(tmp_path: Path, monkeypatch, capsys) -> None:
    prepare(tmp_path, monkeypatch)
    code, payload = _json_call(capsys, ["tui"])
    assert code == 3
    assert payload["ok"] is False
    assert payload["error"]["code"] == "VALIDATION_FAILED"  # type: ignore[index]
    assert payload["error"]["retryable"] is False  # type: ignore[index]

    code = cli.main(["--json", "config", "set", "missing.key", "value"])
    output = capsys.readouterr()
    assert output.err == ""
    error = json.loads(output.out)
    assert code == 3
    assert error["ok"] is False
    assert error["error"]["code"] == "VALIDATION_FAILED"


def test_doctor_warning_exit_code(tmp_path: Path, monkeypatch, capsys) -> None:
    prepare(tmp_path, monkeypatch)
    code = cli.main(["doctor", "preflight"])
    capsys.readouterr()
    assert code in {0, 2}
