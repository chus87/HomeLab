from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.catalog import Catalog
from homelab.commands import catalog as catalog_commands
from homelab.commands import common, configuration
from homelab.config import default_config
from homelab.errors import ConfigurationError, ValidationError
from homelab.models import AdminSettings, HomelabSettings, InstalledApplication
from homelab.runner import CommandResult
from homelab.use_cases import ConfigurationSessionUseCase, ConfigurationUseCase

ROOT = Path(__file__).resolve().parents[2]


class RecordingUi:
    def __init__(self) -> None:
        self.tables: list[tuple[list[str], list[tuple[object, ...]]]] = []
        self.json_values: list[object] = []
        self.messages: list[tuple[str, str]] = []

    def table(self, headers, rows) -> None:
        self.tables.append((list(headers), list(rows)))

    def json(self, value) -> None:
        self.json_values.append(value)

    def print(self, message: str = "") -> None:
        self.messages.append(("print", str(message)))

    def ok(self, message: str) -> None:
        self.messages.append(("ok", message))

    def warning(self, message: str) -> None:
        self.messages.append(("warning", message))

    def error(self, message: str) -> None:
        self.messages.append(("error", message))

    def header(self, message: str) -> None:
        self.messages.append(("header", message))


class MutableConfigStore:
    def __init__(self, runtime: SimpleNamespace) -> None:
        self.runtime = runtime
        self.updates = 0

    def update_settings(self, mutator):
        updated = mutator(self.runtime.settings)
        self.runtime.settings = updated
        self.runtime.config = updated.to_mapping()
        self.updates += 1
        return updated


class FakeState:
    def __init__(self) -> None:
        self.installed = {
            "nginx-proxy-manager": InstalledApplication(
                "nginx-proxy-manager", "2.13.3", True, False, 2, "checksum", {}, (), None, None
            ),
            "omnitools": InstalledApplication(
                "omnitools", "0.6.0", True, False, 2, "checksum", {}, (), None, None
            ),
        }

    def installed_applications(self):
        return tuple(self.installed.values())

    def installed_application(self, app_id: str):
        return self.installed.get(app_id)


class FakeVersionLock:
    def selected(self, app_id, catalog, config):
        return str(config["apps"].get(app_id, {}).get("version") or catalog.get(app_id).versions.recommended)


class FakeStorage:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.mounts: list[Path] = []
        self.configure_calls: list[object] = []

    def network_mounts(self):
        return list(self.mounts)

    def configure_automatic(self, current=None):
        self.configure_calls.append(current)
        data = dict(current or {})
        mode = str(data.get("mode", "local"))
        backend = "nas" if mode == "hybrid" else "local"
        data.update(
            {
                "mode": mode,
                "active_backend": backend,
                "pinned": True,
                "local_root": str(self.root / "data"),
                "nas_root": str(self.root / "nas"),
                "backup_root": str(self.root / "backups"),
                "required_sentinel": ".homelab-nas",
            }
        )
        return data


class SequencedRunner:
    def __init__(self, results: list[CommandResult] | None = None) -> None:
        self.results = list(results or [])
        self.commands: list[list[str]] = []

    def run(self, command, **_kwargs):
        self.commands.append(list(command))
        if self.results:
            return self.results.pop(0)
        return CommandResult(tuple(command), 0, "", "", 0.0)


def make_runtime(tmp_path: Path, *, output_json: bool = False, non_interactive: bool = False):
    catalog = Catalog(ROOT / "apps").load()
    raw = default_config("tester", tmp_path)
    raw["local_root"] = str(tmp_path / "dockers")
    for app_id, module in catalog.active().items():
        raw["apps"][app_id] = {
            "selected": app_id in {"nginx-proxy-manager", "omnitools"},
            "version": module.versions.recommended,
            "domain": "",
            "access": "none",
            "uses_nas": False,
            "storage_paths": {},
            "features": [],
        }
    settings = HomelabSettings.from_mapping(raw)
    ui = RecordingUi()
    context = SimpleNamespace(
        output_json=output_json,
        non_interactive=non_interactive,
        assume_yes=False,
        dry_run=True,
        paths=SimpleNamespace(
            secrets_dir=tmp_path / "secrets",
            cache_dir=tmp_path / "cache",
        ),
        source_root=ROOT,
    )
    runtime = SimpleNamespace(
        catalog=catalog,
        settings=settings,
        config=settings.to_mapping(),
        context=context,
        ui=ui,
        state=FakeState(),
        version_lock=FakeVersionLock(),
        storage=FakeStorage(tmp_path),
        runner=SequencedRunner(),
        logger=SimpleNamespace(),
        reload_count=0,
    )

    def reload_runtime() -> None:
        runtime.reload_count += 1

    runtime.reload = reload_runtime
    runtime.config_store = MutableConfigStore(runtime)

    def save_settings(updated):
        runtime.settings = updated
        runtime.config = updated.to_mapping()

    runtime.application = SimpleNamespace(
        configuration_session=ConfigurationSessionUseCase(
            ConfigurationUseCase(catalog),
            settings_provider=lambda: runtime.settings,
            save_settings=save_settings,
            reload_runtime=reload_runtime,
            validate_current=lambda: None,
        )
    )
    return runtime


def ns(**values):
    return argparse.Namespace(**values)


def test_common_input_helpers_cover_interactive_and_noninteractive(monkeypatch, tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    context = runtime.context

    context.assume_yes = True
    assert common.confirm(context, "seguir") is True
    context.assume_yes = False
    context.non_interactive = True
    assert common.confirm(context, "seguir", True) is True
    assert common.prompt(context, "dato", "predeterminado") == "predeterminado"

    context.non_interactive = False
    monkeypatch.setattr(common.sys.stdin, "isatty", lambda: True)
    answers = iter(["sí", "", " valor "])
    monkeypatch.setattr("builtins.input", lambda _label="": next(answers))
    assert common.confirm(context, "seguir") is True
    assert common.confirm(context, "seguir", True) is True
    assert common.prompt(context, "dato") == "valor"
    monkeypatch.setattr(common.getpass, "getpass", lambda _label: " secreto ")
    assert common.prompt(context, "clave", secret=True) == "secreto"

    assert common.valid_email("persona@example.test")
    assert not common.valid_email("admin@example.com")
    assert not common.valid_email("sin-arroba")
    assert common.parse_selection("", 5) is None
    assert common.parse_selection("A", 3) == {1, 2, 3}
    assert common.parse_selection("N", 3) == set()
    assert common.parse_selection("1,3-5,99,mal", 5) == {1, 3, 4, 5}


def test_common_network_and_admin_configuration(monkeypatch, tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    runtime.runner = SequencedRunner(
        [
            CommandResult(("ip",), 0, "1.1.1.1 via 192.168.1.1 dev eth0 src 192.168.1.20\n", "", 0.0),
            CommandResult(("ip",), 0, "2: eth0 inet 192.168.1.20/24 brd 192.168.1.255 scope global eth0\n", "", 0.0),
        ]
    )
    common.detect_network(runtime)
    assert runtime.settings.network.server_ip == "192.168.1.20"
    assert runtime.settings.network.lan_subnet == "192.168.1.0/24"

    runtime.settings = replace(
        runtime.settings, admin=AdminSettings("bad user", "admin@example.com")
    )
    runtime.config = runtime.settings.to_mapping()
    runtime.context.non_interactive = True
    with pytest.raises(ConfigurationError, match="correo administrativo"):
        common.ensure_admin(runtime)

    runtime.context.non_interactive = False
    answers = iter(["persona@example.test", "usuario_valido"])
    monkeypatch.setattr(common, "prompt", lambda *_args, **_kwargs: next(answers))
    common.ensure_admin(runtime)
    assert runtime.settings.admin.email == "persona@example.test"
    assert runtime.settings.admin.user == "usuario_valido"


def test_catalog_and_apps_presenters_and_mutations(monkeypatch, tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    assert catalog_commands.cmd_catalog(runtime, ns()) == 0
    assert runtime.ui.tables[-1][0][0] == "ID"

    runtime.context.output_json = True
    catalog_commands.cmd_catalog(runtime, ns())
    assert len(runtime.ui.json_values[-1]) == 8
    runtime.context.output_json = False

    catalog_commands.cmd_apps(runtime, ns(apps_action="list"))
    assert any(row[0] == "omnitools" and row[2] == "0.6.0" for row in runtime.ui.tables[-1][1])
    catalog_commands.cmd_apps(runtime, ns(apps_action="enabled"))
    assert ("print", "omnitools") in runtime.ui.messages

    catalog_commands.cmd_apps(runtime, ns(apps_action="features", app_id="pihole"))
    assert runtime.ui.tables[-1][1] == [("dhcp", "no")]
    runtime.context.output_json = True
    catalog_commands.cmd_apps(runtime, ns(apps_action="features", app_id="pihole"))
    assert runtime.ui.json_values[-1]["features"] == [{"id": "dhcp", "enabled": False}]
    runtime.context.output_json = False

    catalog_commands.cmd_apps(
        runtime,
        ns(apps_action="feature", app_id="pihole", feature="dhcp", state="enable"),
    )
    assert runtime.settings.application("pihole").features == ("dhcp",)
    with pytest.raises(ValidationError, match="función no soportada"):
        catalog_commands.cmd_apps(
            runtime,
            ns(apps_action="feature", app_id="pihole", feature="inventada", state="enable"),
        )

    with pytest.raises(ValidationError, match="necesita una aplicación"):
        catalog_commands.cmd_apps(runtime, ns(apps_action="enable", app_ids=[]))
    catalog_commands.cmd_apps(runtime, ns(apps_action="enable", app_ids=["immich"]))
    assert runtime.settings.application("immich").selected
    assert runtime.settings.application("nginx-proxy-manager").selected
    catalog_commands.cmd_apps(runtime, ns(apps_action="disable", app_ids=["immich"]))
    assert not runtime.settings.application("immich").selected

    runtime.context.non_interactive = True
    with pytest.raises(ConfigurationError, match="terminal interactiva"):
        catalog_commands.cmd_apps(runtime, ns(apps_action="select"))
    runtime.context.non_interactive = False
    monkeypatch.setattr("builtins.input", lambda _label="": "N")
    catalog_commands.cmd_apps(runtime, ns(apps_action="select"))
    assert runtime.settings.selected_application_ids() == ()
    with pytest.raises(ValidationError, match="desconocido"):
        catalog_commands.cmd_apps(runtime, ns(apps_action="desconocido"))


def test_version_commands_cover_list_latest_set_and_select(monkeypatch, tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    catalog_commands.cmd_versions(runtime, ns(versions_action="list"))
    assert runtime.ui.tables[-1][0][0] == "Aplicación"

    monkeypatch.setattr(catalog_commands, "latest_for", lambda _runtime, app_id: f"latest-{app_id}")
    catalog_commands.cmd_versions(runtime, ns(versions_action="check"))
    assert all(str(row[-1]).startswith("latest-") for row in runtime.ui.tables[-1][1])

    catalog_commands.cmd_versions(
        runtime,
        ns(versions_action="set", app_id="omnitools", version="latest"),
    )
    assert runtime.settings.application("omnitools").version == "latest-omnitools"

    runtime.context.non_interactive = True
    with pytest.raises(ConfigurationError, match="requiere una terminal"):
        catalog_commands.cmd_versions(runtime, ns(versions_action="select"))
    runtime.context.non_interactive = False
    answers = iter(["R", "L"])
    monkeypatch.setattr("builtins.input", lambda _label="": next(answers))
    catalog_commands.cmd_versions(runtime, ns(versions_action="select"))
    assert runtime.settings.application("nginx-proxy-manager").version == runtime.catalog.get(
        "nginx-proxy-manager"
    ).versions.recommended
    assert runtime.settings.application("omnitools").version == "latest-omnitools"

    with pytest.raises(ValidationError, match="desconocido"):
        catalog_commands.cmd_versions(runtime, ns(versions_action="otro"))


def test_storage_backup_domains_and_config_commands(monkeypatch, tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path, non_interactive=True)
    configuration.cmd_storage(runtime, ns())
    assert runtime.settings.storage.pinned is True
    assert runtime.ui.messages[-1][0] == "ok"

    runtime.context.non_interactive = False
    prompts = iter(["3"])
    monkeypatch.setattr(configuration, "prompt", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(configuration, "confirm", lambda *_args, **_kwargs: False)
    runtime.storage.mounts = []
    with pytest.raises(ConfigurationError, match="ningún NAS"):
        configuration.cmd_storage(runtime, ns())

    password_file = tmp_path / "secrets" / "restic-password"
    prompts = iter(["restic", str(tmp_path / "repo"), str(password_file), "clave-segura"])
    monkeypatch.setattr(configuration, "prompt", lambda *_args, **_kwargs: next(prompts))
    configuration.configure_backup(runtime)
    assert password_file.read_text(encoding="utf-8") == "clave-segura\n"
    assert password_file.stat().st_mode & 0o777 == 0o600
    assert runtime.settings.backup.backend == "restic"

    monkeypatch.setattr(configuration, "ensure_admin", lambda _runtime: None)
    monkeypatch.setattr(configuration, "selected_ids", lambda _runtime: ["omnitools"])
    prompts = iter(["example.duckdns.org", "tools.example.duckdns.org", "L"])
    monkeypatch.setattr(configuration, "prompt", lambda *_args, **_kwargs: next(prompts))
    configuration.configure_domains(runtime)
    assert runtime.settings.duckdns.base_domain == "example.duckdns.org"
    app = runtime.settings.application("omnitools")
    assert app.domain == "tools.example.duckdns.org" and app.access == "lan"

    runtime.context.output_json = True
    configuration.cmd_config(runtime, ns(config_action="show"))
    assert runtime.ui.json_values[-1]["schema_version"] == 4
    configuration.cmd_config(runtime, ns(config_action="validate"))
    configuration.cmd_config(runtime, ns(config_action="set", key="timezone", value='"UTC"'))
    assert runtime.settings.timezone == "UTC"
    configuration.cmd_config(runtime, ns(config_action="set", key="admin.user", value="nuevo"))
    assert runtime.settings.admin.user == "nuevo"
    with pytest.raises(ValidationError, match="desconocido"):
        configuration.cmd_config(runtime, ns(config_action="otro"))
