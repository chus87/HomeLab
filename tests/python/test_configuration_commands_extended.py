from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands.configuration import (
    _config_path,
    _diff,
    _flatten,
    _parse_typed_value,
    _read_path,
    _write_path,
    cmd_config,
)
from homelab.config import default_config
from homelab.errors import ConfigurationError, ValidationError


class UI:
    def __init__(self) -> None:
        self.values: list[object] = []

    def json(self, value) -> None:
        self.values.append(value)

    def ok(self, value) -> None:
        self.values.append(value)

    def table(self, headers, rows) -> None:
        self.values.append((headers, list(rows)))

    def print(self, value) -> None:
        self.values.append(value)


class Store:
    def __init__(self, config: dict[str, object], tmp_path: Path) -> None:
        self.user = "tester"
        self.home = tmp_path
        self.config = config
        self.saved: list[dict[str, object]] = []

    def update_settings(self, callback) -> None:
        from homelab.models.configuration import settings_from_json

        updated = callback(settings_from_json(self.config))
        self.config = updated.to_mapping()
        self.saved.append(self.config)

    def save(self, data) -> None:
        self.config = data
        self.saved.append(data)


class Catalog:
    def active(self):
        return {
            "demo": SimpleNamespace(versions=SimpleNamespace(recommended="1.0")),
        }


class Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, command, capture=False):
        self.calls.append(command)
        path = Path(command[-1])
        data = json.loads(path.read_text(encoding="utf-8"))
        data["timezone"] = "UTC"
        path.write_text(json.dumps(data), encoding="utf-8")


class RuntimeFake:
    def __init__(self, tmp_path: Path, *, structured: bool = True) -> None:
        self.config = default_config("tester", tmp_path)
        self.config_store = Store(self.config, tmp_path)
        self.catalog = Catalog()
        self.context = SimpleNamespace(output_json=structured, output_json_lines=False)
        self.ui = UI()
        self.runner = Runner()
        self.reloads = 0

    def reload(self) -> None:
        self.reloads += 1
        self.config = self.config_store.config


def args(action: str, **kwargs):
    base = {"config_action": action, "config_dry_run": False, "key": None, "value": None, "path": None}
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_typed_config_helpers_cover_valid_and_invalid_values() -> None:
    assert _config_path("a.b") == ("a", "b")
    with pytest.raises(ValidationError):
        _config_path("...")
    data = {"a": {"b": 1}}
    assert _read_path(data, ("a", "b")) == 1
    with pytest.raises(ValidationError):
        _read_path(data, ("missing",))
    assert _write_path(data, ("a", "b"), 2)["a"]["b"] == 2
    with pytest.raises(ValidationError):
        _write_path({"a": 1}, ("a", "b"), 2)

    assert _parse_typed_value("sí", False, key="x") is True
    assert _parse_typed_value("0", True, key="x") is False
    with pytest.raises(ValidationError):
        _parse_typed_value("maybe", True, key="x")
    assert _parse_typed_value("42", 1, key="x") == 42
    with pytest.raises(ValidationError):
        _parse_typed_value("x", 1, key="x")
    assert _parse_typed_value('["a"]', [], key="x") == ["a"]
    for invalid in ("x", '"x"'):
        with pytest.raises(ValidationError):
            _parse_typed_value(invalid, [], key="x")
    assert _parse_typed_value("null", None, key="x") is None
    with pytest.raises(ValidationError):
        _parse_typed_value("value", None, key="x")
    assert _parse_typed_value('"text"', "", key="x") == "text"
    assert _parse_typed_value("plain", "", key="x") == "plain"
    with pytest.raises(ValidationError):
        _parse_typed_value('"bad\\q"', "", key="x")
    with pytest.raises(ValidationError):
        _parse_typed_value("x", {"a": 1}, key="x")  # type: ignore[arg-type]

    assert _flatten({"b": 2, "a": {"x": True}}) == [("a.x", True), ("b", 2)]
    assert _flatten(3, "x") == [("x", 3)]
    assert _diff({"a": 1}, {"a": 2, "b": 3}) == [
        {"key": "a", "before": 1, "after": 2},
        {"key": "b", "before": None, "after": 3},
    ]
    assert _diff({"a": 1}, {}) == [{"key": "a", "before": 1, "after": None}]
    assert _diff(1, 1) == []


def test_config_read_set_unset_diff_export_import_and_validate(tmp_path: Path) -> None:
    runtime = RuntimeFake(tmp_path)
    assert cmd_config(runtime, args("list")) == 0
    assert cmd_config(runtime, args("show")) == 0
    assert cmd_config(runtime, args("get", key="timezone")) == 0
    assert cmd_config(runtime, args("validate")) == 0

    assert cmd_config(runtime, args("set", key="timezone", value="UTC", config_dry_run=True)) == 0
    assert runtime.config["timezone"] == "Europe/Madrid"
    assert cmd_config(runtime, args("set", key="timezone", value="UTC")) == 0
    assert runtime.config["timezone"] == "UTC"
    assert runtime.reloads == 1

    assert cmd_config(runtime, args("unset", key="timezone", config_dry_run=True)) == 0
    assert runtime.config["timezone"] == "UTC"
    assert cmd_config(runtime, args("unset", key="timezone")) == 0
    assert runtime.config["timezone"] == "Europe/Madrid"

    assert cmd_config(runtime, args("diff")) == 0
    compare = tmp_path / "other.json"
    compare.write_text(json.dumps(runtime.config), encoding="utf-8")
    assert cmd_config(runtime, args("diff", path=str(compare))) == 0
    compare.write_text("[]", encoding="utf-8")
    with pytest.raises(ValidationError):
        cmd_config(runtime, args("diff", path=str(compare)))
    compare.write_text("bad", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        cmd_config(runtime, args("diff", path=str(compare)))

    export = tmp_path / "export.json"
    assert cmd_config(runtime, args("export", path=str(export))) == 0
    assert json.loads(export.read_text(encoding="utf-8"))["timezone"] == "Europe/Madrid"
    assert cmd_config(runtime, args("export")) == 0

    imported = default_config("tester", tmp_path)
    imported["timezone"] = "UTC"
    source = tmp_path / "import.json"
    source.write_text(json.dumps(imported), encoding="utf-8")
    assert cmd_config(runtime, args("import", path=str(source), config_dry_run=True)) == 0
    assert runtime.config["timezone"] == "Europe/Madrid"
    assert cmd_config(runtime, args("import", path=str(source))) == 0
    assert runtime.config["timezone"] == "UTC"
    source.write_text("[]", encoding="utf-8")
    with pytest.raises(ValidationError):
        cmd_config(runtime, args("import", path=str(source)))
    source.write_text("bad", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        cmd_config(runtime, args("import", path=str(source)))


def test_config_edit_human_presentation_and_unknown_action(tmp_path: Path, monkeypatch) -> None:
    runtime = RuntimeFake(tmp_path, structured=False)
    assert cmd_config(runtime, args("list")) == 0
    assert runtime.ui.values and isinstance(runtime.ui.values[-1], tuple)
    assert cmd_config(runtime, args("get", key="timezone")) == 0

    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)
    with pytest.raises(ConfigurationError, match="VISUAL"):
        cmd_config(runtime, args("edit"))

    monkeypatch.setenv("EDITOR", "fake-editor --mode safe")
    assert cmd_config(runtime, args("edit", config_dry_run=True)) == 0
    assert runtime.config["timezone"] == "Europe/Madrid"
    assert cmd_config(runtime, args("edit")) == 0
    assert runtime.config["timezone"] == "UTC"
    assert runtime.runner.calls[-1][:3] == ["fake-editor", "--mode", "safe"]

    with pytest.raises(ValidationError, match="desconocido"):
        cmd_config(runtime, args("unknown"))
