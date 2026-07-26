from __future__ import annotations

import argparse
import os
import subprocess
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.commands import catalog as catalog_commands
from homelab.commands.configuration import configure_backup, configure_domains, configure_storage
from homelab.errors import CommandError, ConfigurationError, RestoreError, ValidationError
from homelab.models import InstalledApplication
from homelab.operations.restore import RestoreManager, _RestoreTransaction
from homelab.planning import Planner
from homelab.prompts import ScriptedPrompt
from homelab.runner import CommandResult, CommandRunner
from homelab.storage import NasStatus, StorageManager
from homelab.systemd import SystemdInstaller, _systemd_quote
from test_operation_workflows import configured_runtime


class _Process:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.pid = 123


class _Spawner:
    def __init__(self, codes: list[int]) -> None:
        self.codes = list(codes)
        self.calls = 0

    def spawn(self, _request):
        self.calls += 1
        return _Process(self.codes.pop(0))


class _Monitor:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)

    def communicate(self, _process, _request):
        value = self.outcomes.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


def test_runner_remaining_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("homelab.runner.ProcessSpawner.environment", lambda env, *, inherit_environment: {"x": "1"})
    assert CommandRunner._environment(None, inherit_environment=False) == {"x": "1"}
    terminated = []
    monkeypatch.setattr("homelab.runner.ProcessTerminator.terminate", lambda process, grace: terminated.append((process, grace)))
    process = _Process()
    CommandRunner._terminate_group(process, 1.5)  # type: ignore[arg-type]
    assert terminated == [(process, 1.5)]

    assert CommandRunner(dry_run=True).run(["echo", "x"]).returncode == 0

    sleeps: list[float] = []
    monkeypatch.setattr("homelab.runner.time.sleep", sleeps.append)
    runner = CommandRunner(
        spawner=_Spawner([0, 0]),  # type: ignore[arg-type]
        monitor=_Monitor([subprocess.TimeoutExpired("x", 1), ("ok", "")]),  # type: ignore[arg-type]
    )
    assert runner.run(["x"], timeout=1, retries=1).stdout == "ok"
    assert sleeps

    runner = CommandRunner(
        spawner=_Spawner([2, 0]),  # type: ignore[arg-type]
        monitor=_Monitor([("", "retry"), ("done", "")]),  # type: ignore[arg-type]
    )
    assert runner.run(["x"], retries=1, retry_codes=(2,)).stdout == "done"

    long_error = "x" * 1100
    runner = CommandRunner(
        spawner=_Spawner([3]),  # type: ignore[arg-type]
        monitor=_Monitor([("", long_error)]),  # type: ignore[arg-type]
    )
    with pytest.raises(CommandError) as caught:
        runner.run(["secret"], secret_values=("secret",))
    assert len(str(caught.value)) < 1100
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("value", ["a\x00b", "a\nb", "a\rb"])
def test_systemd_quote_rejects_control_characters(value: str) -> None:
    with pytest.raises(ValueError):
        _systemd_quote(value)


def test_systemd_install_cleanup_disabled_duckdns_and_nas(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    context = SimpleNamespace(
        paths=SimpleNamespace(
            state_dir=state,
            home=tmp_path,
            config_file=tmp_path / "config.json",
            user="tester",
            locks_dir=tmp_path / "locks",
        )
    )

    class Runner:
        def __init__(self) -> None:
            self.calls = []
            self.fail = True
        def run(self, args, **kwargs):
            self.calls.append((tuple(args), kwargs))
            if self.fail:
                self.fail = False
                raise OSError("install")
            return CommandResult(tuple(args), 0, "", "", 0)

    runner = Runner()
    installer = SystemdInstaller(context, {"duckdns": {"enabled": False, "base_domain": ""}}, runner)  # type: ignore[arg-type]
    with pytest.raises(OSError):
        installer._install("demo.service", "x")
    assert list(state.iterdir()) == []
    installer.install_duckdns()

    units: list[str] = []
    installer._install = lambda name, _content, mode="0644": units.append(name)  # type: ignore[method-assign]
    installer.config = {
        "duckdns": {"enabled": False, "base_domain": ""},
        "storage": {"active_backend": "nas"},
        "schedules": {"backup_time": "03:00", "backup_days": ["Mon"], "system_update_day": "Sun", "system_update_time": "04:00"},
    }
    monkeypatch.setattr("homelab.systemd.pwd.getpwnam", lambda _user: SimpleNamespace(pw_gid=1000))
    monkeypatch.setattr("homelab.systemd.grp.getgrgid", lambda _gid: SimpleNamespace(gr_name="users"))
    installer.install_all()
    assert "homelab-start.service" in units
    assert any("homelab-nas-watch.timer" in call[0] for call in runner.calls)


def _storage(tmp_path: Path, *, dry_run: bool = False, insecure: bool = False):
    context = SimpleNamespace(dry_run=dry_run, allow_insecure_permissions=insecure)
    config = {
        "local_root": str(tmp_path / "local"),
        "storage": {"nas_mount": "", "nas_root": "", "active_backend": "local", "mode": "auto", "pinned": False},
        "apps": {},
    }
    runner = SimpleNamespace(run=lambda args, **kwargs: CommandResult(tuple(args), 0, "", "", 0))
    return StorageManager(context, config, runner)


def test_storage_remaining_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manager = _storage(tmp_path)
    mount = tmp_path / "nas"
    root = mount / "dockers"
    root.mkdir(parents=True)
    (root / ".homelab-nas").write_text("ok")
    monkeypatch.setattr(manager, "network_mounts", lambda: [(mount, "nfs")])
    assert manager.nas_status().mountpoint == mount

    manager.config["storage"].update({"nas_mount": str(mount), "nas_root": str(tmp_path / "outside")})
    monkeypatch.setattr(manager, "_find_mount", lambda _path: (mount, "nfs"))
    status = manager.nas_status()
    assert not status.available and "escapa" in status.detail

    local = Path(manager.config["local_root"])
    local.mkdir()
    target = local / "backup"
    target.symlink_to(local, target_is_directory=True)
    manager.config["storage"]["nas_root"] = ""
    with pytest.raises(ConfigurationError, match="enlace simbólico"):
        manager.validate_backup_root(target)

    manager.config["storage"].update({"nas_mount": str(mount), "nas_root": str(root)})
    monkeypatch.setattr(manager, "nas_status", lambda: NasStatus(True, mount, "nfs", "ok"))
    monkeypatch.setattr(manager, "_find_mount", lambda _path: (mount, "nfs"))
    data = root / "app"
    data.mkdir()
    manager.validate_installed_paths({"data": str(data)}, require_write=False)

    resource = SimpleNamespace(id="data", write_ids=(), fallback_mode=0o750)
    chmods = []
    monkeypatch.setattr("homelab.storage.os.chmod", lambda path, mode: chmods.append(mode))
    manager.apply_permissions("app", resource, data)
    assert chmods == [0o750]

    resource = SimpleNamespace(id="data", write_ids=((1000, 1000),), fallback_mode=0o750)
    monkeypatch.setattr("homelab.storage.shutil.which", lambda _name: None)
    warnings = []
    manager.context.allow_insecure_permissions = True
    manager.logger = SimpleNamespace(warning=lambda *args: warnings.append(args))
    manager.runner = SimpleNamespace(run=lambda *_args, **_kwargs: CommandResult((), 1, "", "", 0))
    manager.apply_permissions("app", resource, data)
    assert warnings


def test_configuration_remaining_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        mount = tmp_path / "nas"
        monkeypatch.setattr(runtime.storage, "network_mounts", lambda: [(mount, "nfs")])
        storage = configure_storage(runtime, ScriptedPrompt(["3"]))
        assert storage["mode"] == "hybrid"

        password_file = tmp_path / "existing-password"
        password_file.write_text("secret\n")
        configure_backup(runtime, ScriptedPrompt(["restic", str(tmp_path / "repo"), str(password_file)]))

        runtime.config_store.update(lambda data: (data["apps"]["nginx-proxy-manager"].update({"selected": True}) or data))
        runtime.reload()
        configure_domains(runtime, ScriptedPrompt(["admin", ""]))

        runtime.config_store.update(lambda data: (data["apps"]["omnitools"].update({"selected": True}) or data))
        runtime.reload()
        with pytest.raises(ValidationError, match="acceso"):
            configure_domains(runtime, ScriptedPrompt(["admin", "", "omni.example.test", "invalid"]))
    finally:
        runtime.close()


def _installed(app_id: str, *, version: str = "1.0", enabled: bool = True, checksum: str = "old") -> InstalledApplication:
    return InstalledApplication(app_id, version, enabled, False, 1, checksum, {}, (), None, None)


def test_planner_action_warnings_and_stop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        assert Planner._action(_installed("x", version="1"), "2", "old") == "upgrade"
        assert Planner._action(_installed("x", version="2"), "1", "old") == "downgrade"
        assert Planner._action(_installed("x", checksum="different"), "1.0", "old") == "reconfigure"
        assert Planner._action(_installed("x", enabled=False), "1.0", "old") == "start"

        planner = Planner(runtime.catalog, runtime.config, runtime.state, runtime.version_lock, runtime.storage)
        plans = planner._build_stop_plans({"omnitools": _installed("omnitools")}, set())
        assert plans[0].action == "stop"
        assert planner._build_stop_plans({"unknown": _installed("unknown")}, set()) == []
    finally:
        runtime.close()


def test_runtime_and_composition_factories(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runtime = configured_runtime(tmp_path, monkeypatch)
    try:
        runtime.lock_data = {"apps": {}}
        assert runtime.lock_data == {"apps": {}}
        _ = runtime.secrets
        app = runtime.application
        assert app.apply.executor_factory() is not None
        assert app.domains.manager_factory() is not None
        assert app.doctor.doctor_factory() is not None
        assert app.runtime.manager_factory() is not None
        assert app.runtime.systemd_factory() is not None

        # post_apply: rama sin dominios y rama con dominio/proxy instalado.
        monkeypatch.setattr("homelab.composition.CredentialExporter.write", lambda _self: None)
        app.apply.post_apply()
        runtime.config_store.update(lambda data: (data["apps"]["omnitools"].update({"domain": "omni.test", "access": "lan"}) or data))
        runtime.reload()
        app = runtime.application
        monkeypatch.setattr(runtime.state, "installed_application", lambda app_id: _installed(app_id) if app_id == "nginx-proxy-manager" else None)
        called = []
        monkeypatch.setattr("homelab.operations.domains.DomainManager.apply", lambda _self: called.append(True))
        monkeypatch.setattr("homelab.composition.CredentialExporter.write", lambda _self: None)
        app.apply.post_apply()
        assert called
    finally:
        runtime.close()


def test_restore_remaining_paths(tmp_path: Path) -> None:
    module = SimpleNamespace(restore=SimpleNamespace(supported=False))
    manager = RestoreManager(
        SimpleNamespace(paths=SimpleNamespace(state_dir=tmp_path, locks_dir=tmp_path)),
        {"local_root": str(tmp_path)},
        SimpleNamespace(get=lambda _app: module),
        SimpleNamespace(installed_application=lambda _app: None),
        SimpleNamespace(), SimpleNamespace(), SimpleNamespace(), SimpleNamespace(), SimpleNamespace(),
    )
    with pytest.raises(RestoreError, match="no permite"):
        manager._prepare_transaction("app", "src")
    module.restore.supported = True
    with pytest.raises(RestoreError, match="no está instalado"):
        manager._prepare_transaction("app", "src")

    installed = _installed("app")
    transaction = _RestoreTransaction("app", "src", installed, tmp_path)
    manager.backup = SimpleNamespace(materialize=lambda *_args: (tmp_path, None), verify=lambda _path: {"application": "other"})
    with pytest.raises(RestoreError, match="pertenece"):
        manager._materialize_and_verify(transaction)

    primary = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        manager._handle_failure(transaction, primary)


def test_storage_prepare_paths_dry_run_does_not_create(tmp_path: Path) -> None:
    manager = _storage(tmp_path, dry_run=True)
    resource = SimpleNamespace(id="data", write_ids=(), fallback_mode=0o750)
    target = tmp_path / "local" / "a" / "data"
    manager.prepare_paths(
        "a",
        SimpleNamespace(get=lambda _id: SimpleNamespace(storage=(resource,))),
        {"data": str(target)},
    )
    assert not target.exists()
