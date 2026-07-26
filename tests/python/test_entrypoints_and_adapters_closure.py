from __future__ import annotations

import argparse
import importlib
import json
import logging
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab import cli, cli_dispatch
from homelab.cli_parser import HomelabArgumentParser, build_parser
from homelab.dotenv import parse_dotenv
from homelab.errors import HomelabError, LockError, ValidationError
from homelab.locks import file_lock
from homelab.logging import JsonLineFormatter, SecureRotatingFileHandler, configure_logging
from homelab.prompts import PromptOption, ScriptedPrompt
from homelab.runner import CommandResult
from homelab.ui import Ui


class DummyRuntime:
    def __init__(self, tmp_path: Path, *, structured: bool = False, json_lines: bool = False) -> None:
        self.context = SimpleNamespace(
            source_root=tmp_path,
            output_json=structured,
            output_json_lines=json_lines,
        )
        self.ui = RecordingUi()
        self.runner = SimpleNamespace(run=lambda *a, **k: CommandResult(("cmd",), 7, "out", "err", 1.25))


class RecordingUi:
    def __init__(self) -> None:
        self.printed: list[str] = []
        self.json_values: list[object] = []
        self.success: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.failures: list[tuple[HomelabError, str]] = []

    def print(self, value: str = "") -> None:
        self.printed.append(value)

    def json(self, value: object) -> None:
        self.json_values.append(value)

    def finalize_success(self, *, command: str, exit_code: int = 0) -> None:
        self.success.append((command, exit_code))

    def error(self, value: str) -> None:
        self.errors.append(value)

    def finalize_error(self, error: HomelabError, *, command: str) -> None:
        self.failures.append((error, command))


def test_module_version_fallback_and_environment_candidate(tmp_path: Path, monkeypatch) -> None:
    import homelab

    version_file = tmp_path / "VERSION"
    version_file.write_text("9.8.7\n", encoding="utf-8")
    monkeypatch.setenv("HOMELAB_ROOT", str(tmp_path))
    assert homelab._version() == "9.8.7"
    version_file.unlink()
    monkeypatch.setattr(homelab.Path, "is_file", lambda _self: False)
    assert homelab._version() == "4.1.0"


def test_main_module_raises_system_exit(monkeypatch) -> None:
    monkeypatch.setattr("homelab.cli.main", lambda: 23)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("homelab.__main__", run_name="__main__")
    assert exc.value.code == 23


def test_cli_argument_errors_human_json_and_json_lines(capsys) -> None:
    assert cli.main(["--unknown"]) == 2
    captured = capsys.readouterr()
    assert "usage:" in captured.err
    assert "Argumentos no válidos" in captured.err

    assert cli.main(["--json", "--unknown"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "VALIDATION_FAILED"

    assert cli.main(["--json-lines", "--unknown"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["event"] == "error"


def test_cli_without_command_help_or_menu(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    assert cli.main([]) == 0
    assert "Comandos por categoría" in capsys.readouterr().out

    calls: list[str] = []
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000)

    class RuntimeStub:
        def __init__(self, context, ui) -> None:
            self.context = context
            self.ui = ui
        def close(self) -> None:
            calls.append("close")

    monkeypatch.setattr(cli, "Runtime", RuntimeStub)
    monkeypatch.setattr(cli, "dispatch", lambda runtime, args: calls.append(args.command) or 0)
    assert cli.main([]) == 0
    assert calls == ["menu", "close"]


def test_cli_root_restriction_and_internal_duckdns(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0)
    assert cli.main(["apply"]) == 5
    assert "sin" in capsys.readouterr().out

    config = tmp_path / "config.json"
    config.write_text('{"duckdns":{"base_domain":""}}', encoding="utf-8")
    assert cli.main(["--config", str(config), "internal", "duckdns-update"]) == 0


def test_cli_development_structured_plain_and_all_error_paths(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cli, "run_development_command", lambda *a: print("dev-out") or 7)
    assert cli.main(["docs"]) == 7
    assert "dev-out" in capsys.readouterr().out

    assert cli.main(["--json", "docs"]) == 7
    payload = json.loads(capsys.readouterr().out)
    assert payload["data"]["returncode"] == 7
    assert payload["data"]["stdout"] == "dev-out\n"

    class RuntimeStub:
        instances: list["RuntimeStub"] = []
        def __init__(self, context, ui) -> None:
            self.context = context
            self.ui = ui
            self.closed = False
            self.__class__.instances.append(self)
        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(cli, "Runtime", RuntimeStub)
    for exc, expected in (
        (ValidationError("bad"), 3),
        (KeyboardInterrupt(), 6),
        (RuntimeError("boom"), 1),
    ):
        monkeypatch.setattr(cli, "dispatch", lambda *a, exc=exc: (_ for _ in ()).throw(exc))
        assert cli.main(["catalog"]) == expected
        capsys.readouterr()
        assert RuntimeStub.instances[-1].closed is True


def test_parser_subparser_help_and_flags() -> None:
    parser = HomelabArgumentParser(prog="child")
    assert parser.format_help().endswith("\n")
    parser = build_parser()
    text = parser.format_help()
    assert "[modifica]" in text
    assert "[modifica, privilegios]" in text


def test_dispatch_helpers_and_errors(tmp_path: Path, monkeypatch) -> None:
    plain = DummyRuntime(tmp_path)
    assert cli_dispatch._print_completion(plain, "bash") == 0
    assert plain.ui.printed and "homelab" in plain.ui.printed[0]

    structured = DummyRuntime(tmp_path, structured=True)
    assert cli_dispatch._print_completion(structured, "fish") == 0
    assert structured.ui.json_values[0]["shell"] == "fish"  # type: ignore[index]

    assert cli_dispatch._run_system_script(plain, "system/x.sh") == 7
    assert not plain.ui.json_values
    assert cli_dispatch._run_system_script(structured, "system/x.sh") == 7
    assert structured.ui.json_values[-1]["duration"] == 1.25  # type: ignore[index]

    monkeypatch.setattr(cli_dispatch, "run_tui", lambda runtime: 9)
    assert cli_dispatch._run_tui(plain) == 9
    with pytest.raises(ValidationError):
        cli_dispatch._run_tui(structured)

    monkeypatch.setattr(cli_dispatch, "command_spec", lambda _name: None)
    with pytest.raises(RuntimeError, match="no registrado"):
        cli_dispatch.dispatch(plain, argparse.Namespace(command="missing"))

    monkeypatch.setattr(
        cli_dispatch,
        "command_spec",
        lambda _name: SimpleNamespace(handler_name="absent"),
    )
    with pytest.raises(RuntimeError, match="sin handler"):
        cli_dispatch.dispatch(plain, argparse.Namespace(command="anything"))


def test_internal_duckdns_success_with_update_and_all_errors(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config.json"
    config.write_text('{"duckdns":{"base_domain":"home.example"}}', encoding="utf-8")
    calls: list[str] = []

    class Client:
        def __init__(self, path: Path) -> None:
            assert path == Path("/etc/homelab/secrets/duckdns-token")
        def update(self, base: str) -> None:
            calls.append(base)

    monkeypatch.setattr(cli_dispatch, "DuckDnsClient", Client)
    ui = RecordingUi()
    assert cli_dispatch.internal_duckdns(SimpleNamespace(config=str(config)), ui) == 0
    assert calls == ["home.example"]
    assert ui.success == [("internal", 0)]

    for bad in (tmp_path / "missing.json", tmp_path / "invalid.json"):
        if bad.name == "invalid.json":
            bad.write_text("{", encoding="utf-8")
        ui = RecordingUi()
        assert cli_dispatch.internal_duckdns(SimpleNamespace(config=str(bad)), ui) == 1
        assert ui.failures and ui.failures[0][1] == "internal"

    def failing_update(self, base: str) -> None:
        raise ValidationError("duckdns failed")
    monkeypatch.setattr(Client, "update", failing_update)
    ui = RecordingUi()
    assert cli_dispatch.internal_duckdns(SimpleNamespace(config=str(config)), ui) == 3


def test_dotenv_all_valid_and_invalid_forms(tmp_path: Path) -> None:
    missing = tmp_path / "missing.env"
    assert parse_dotenv(missing) == {}
    path = tmp_path / ".env"
    path.write_text(
        "\n# comment\nexport A=one\nB=\"two words\"\nEMPTY=\nC='quoted'\n",
        encoding="utf-8",
    )
    assert parse_dotenv(path) == {"A": "one", "B": "two words", "EMPTY": "", "C": "quoted"}

    for content, text in (
        ("NO_EQUALS", "KEY=VALUE"),
        ("1BAD=x", "variable no válida"),
        ('A="unterminated', "No closing quotation"),
        ("A=two words", "espacios sin comillas"),
    ):
        path.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match=text):
            parse_dotenv(path)


def test_file_lock_success_wait_timeout_and_cleanup(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "locks" / "x.lock"
    with file_lock(target, timeout=0):
        assert target.exists()

    calls = iter([0.0, 0.0, 1.0])
    monkeypatch.setattr("homelab.locks.time.monotonic", lambda: next(calls))
    monkeypatch.setattr("homelab.locks.time.sleep", lambda _value: None)
    def busy_flock(_fd, operation):
        import fcntl
        if operation & fcntl.LOCK_NB:
            raise BlockingIOError()
    monkeypatch.setattr("homelab.locks.fcntl.flock", busy_flock)
    with pytest.raises(LockError):
        with file_lock(target, timeout=0.5):
            pass

    monkeypatch.setattr("homelab.locks.time.monotonic", lambda: 0.0)
    with pytest.raises(LockError):
        with file_lock(target, timeout=0):
            pass


def test_logging_optional_fields_exception_rollover_and_reconfigure(tmp_path: Path, monkeypatch) -> None:
    formatter = JsonLineFormatter()
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "password=secret", (), None)
    record.operation_id = "op-token=abc"  # type: ignore[attr-defined]
    data = json.loads(formatter.format(record))
    assert data["operation_id"].endswith("<redacted>")
    assert "<redacted>" in data["message"]

    try:
        raise ValueError("api_key=hidden")
    except ValueError:
        record.exc_info = sys.exc_info()
    assert "<redacted>" in json.loads(formatter.format(record))["exception"]

    path = tmp_path / "app.log"
    handler = SecureRotatingFileHandler(path)
    path.write_text("x" * 20, encoding="utf-8")
    rotated = Path(f"{path}.1")
    rotated.write_text("old", encoding="utf-8")
    monkeypatch.setattr(type(handler).__mro__[1], "doRollover", lambda self: None)
    handler.doRollover()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert oct(rotated.stat().st_mode & 0o777) == "0o600"
    handler.close()

    logger = configure_logging(tmp_path, verbose=True, json_only=False)
    assert logger.level == logging.DEBUG and len(logger.handlers) == 2
    logger = configure_logging(tmp_path, verbose=False, json_only=True)
    assert logger.level == logging.INFO and len(logger.handlers) == 1
    for item in logger.handlers:
        item.close()


def test_scripted_prompt_affirmative_string() -> None:
    prompt = ScriptedPrompt(["sí"])
    assert prompt.confirm("¿Sí?") is True
    with pytest.raises(ValidationError):
        ScriptedPrompt(["missing"]).select("elige", [PromptOption("ok", "Ok")])
