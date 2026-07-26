from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from homelab.catalog import Catalog
from homelab.commands.catalog import cmd_apps
from homelab.config import ConfigStore, default_config
from homelab.context import AppContext
from homelab.db import StateStore
from homelab.errors import BackupError, CommandError
from homelab.models.configuration import HomelabSettings
from homelab.models import CapabilitiesDefinition, ApplicationPlan, ExecutionPlan
from homelab.operations.apply import ApplicationExecutor
from homelab.operations.backup import BackupManager
from homelab.operations.domains import DomainManager
from homelab.runner import CommandResult, CommandRunner
from homelab.self_runtime import DEFAULT_RUNTIME_BASE, DEFAULT_RUNTIME_BINARY, RuntimeManager
from homelab.services.docker import DockerService
from homelab.storage import StorageManager
from homelab.versions import VersionLockStore

ROOT = Path(__file__).resolve().parents[2]


class FakeUi:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def ok(self, message: str) -> None:
        self.messages.append(message)


class DesiredStateCatalog:
    def __init__(self) -> None:
        self.module = SimpleNamespace(id="demo", order=1, name="Demo")

    def active(self) -> dict[str, Any]:
        return {"demo": self.module}

    def get(self, app_id: str) -> Any:
        if app_id != "demo":
            raise KeyError(app_id)
        return self.module

    def closure(self, app_ids) -> set[str]:
        return set(app_ids)

    def topological_order(self, app_ids) -> list[str]:
        return list(app_ids)


class MemoryConfigStore:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def update(self, mutator) -> dict[str, Any]:
        self.data = mutator(deepcopy(self.data))
        return deepcopy(self.data)

    def update_settings(self, mutator):
        settings = HomelabSettings.from_mapping(self.data)
        result = mutator(settings)
        self.data = result.to_mapping()
        return result


class DesiredStateOnly:
    def __init__(self) -> None:
        self.enabled = True

    def applications(self) -> dict[str, dict[str, Any]]:
        return {"demo": {"version": "1.0", "enabled": self.enabled}}

    def application(self, _app_id: str) -> dict[str, Any]:
        return {"version": "1.0", "enabled": self.enabled}

    def set_application_enabled(self, _app_id: str, _enabled: bool) -> None:
        raise AssertionError("apps enable/disable no debe modificar el estado aplicado")


def test_apps_disable_changes_only_desired_state() -> None:
    config = {"apps": {"demo": {"selected": True}}}
    runtime = SimpleNamespace(
        catalog=DesiredStateCatalog(),
        config=config,
        config_store=MemoryConfigStore(config),
        state=DesiredStateOnly(),
        context=SimpleNamespace(non_interactive=False),
        ui=FakeUi(),
    )
    runtime.reload = lambda: setattr(runtime, "config", runtime.config_store.data)
    args = argparse.Namespace(apps_action="disable", app_ids=["demo"])

    assert cmd_apps(runtime, args) == 0
    assert runtime.config["apps"]["demo"]["selected"] is False
    assert runtime.state.enabled is True
    assert "homelab apply" in runtime.ui.messages[-1]


class OperationState:
    def __init__(self) -> None:
        self.finished: tuple[str, str, dict[str, Any]] | None = None

    def begin_operation(self, _command: str) -> str:
        return "op-test"

    def step(self, *_args, **_kwargs) -> None:
        pass

    def finish_operation(self, operation_id: str, status: str, **kwargs) -> None:
        self.finished = (operation_id, status, kwargs)


class PartiallyFailingExecutor(ApplicationExecutor):
    def __init__(self, state: OperationState) -> None:
        self.state = state  # type: ignore[assignment]

    def ensure_runtime(self) -> None:
        pass

    def apply_one(self, _operation_id: str, plan: ApplicationPlan) -> None:
        if plan.app_id == "second":
            raise CommandError("fallo intencionado")


def _plan_item(app_id: str) -> ApplicationPlan:
    return ApplicationPlan(
        app_id=app_id,
        name=app_id,
        action="install",
        current_version=None,
        target_version="1.0",
        dependencies=(),
        storage=(),
        domain=None,
    )


def test_apply_records_partial_success_after_an_earlier_change() -> None:
    state = OperationState()
    executor = PartiallyFailingExecutor(state)
    plan = ExecutionPlan((_plan_item("first"), _plan_item("second")), generated_at="now")

    with pytest.raises(CommandError):
        executor.execute(plan)

    assert state.finished is not None
    assert state.finished[1] == "partially_succeeded"
    assert state.finished[2]["rollback_status"] == "succeeded"


class FakeDockerForApply:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []

    def project_running(self, _app_dir: Path) -> bool:
        return False

    def compose_unlocked(self, app_dir: Path, args: list[str], **_kwargs) -> CommandResult:
        self.commands.append(tuple(args))
        return CommandResult(tuple(args), 0, "{}", "", 0.0)

    def pull_references(self, _references: list[str]) -> None:
        pass

    def write_image_lock(self, app_dir: Path) -> list[dict[str, str]]:
        (app_dir / "compose.lock.yaml").write_text("services: {}\n", encoding="utf-8")
        return [
            {
                "service": "demo",
                "reference": "example/demo:1.0",
                "resolved": "example/demo@sha256:abc",
                "image_id": "sha256:abc",
            }
        ]

    def compose(self, _app_dir: Path, args: list[str], **_kwargs) -> CommandResult:
        self.commands.append(tuple(args))
        return CommandResult(tuple(args), 0, "", "", 0.0)


class FakeHooksForApply:
    def __init__(self, context: AppContext, config: dict[str, Any]) -> None:
        self.context = context
        self.config = config

    def run(
        self,
        app_id: str,
        hook: str,
        *,
        app_dir: Path,
        storage_paths: dict[str, str],
        **_kwargs,
    ) -> None:
        if hook != "configure":
            return
        (app_dir / ".env").write_text("APP=demo\n", encoding="utf-8")
        secret = self.context.paths.secrets_dir / f"{app_id}.env"
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_text("GENERATED=secret\n", encoding="utf-8")
        first_path = Path(next(iter(storage_paths.values())))
        first_path.mkdir(parents=True, exist_ok=True)
        (first_path / "created-during-failed-install").write_text("temporary", encoding="utf-8")


class FakeHealth:
    def wait(self, *_args, **_kwargs) -> None:
        pass


class FakeBackup:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config


def test_failed_new_install_restores_config_lock_state_secrets_and_storage(
    tmp_path: Path, monkeypatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    context = AppContext.build(ROOT)
    context.paths.prepare()
    catalog = Catalog(ROOT / "apps").load()
    module = catalog.get("lubelogger")
    config = default_config("tester", home)
    config["local_root"] = str(home / "dockers")
    config["storage"]["pinned"] = True
    config["apps"]["lubelogger"] = {
        "selected": True,
        "version": module.versions.recommended,
        "domain": "",
        "access": "none",
        "uses_nas": False,
        "storage_paths": {},
    }
    config_store = ConfigStore(context.paths.config_file, "tester", home)
    config_store.save(config)
    lock = VersionLockStore(context.paths.versions_lock, "4.1.0")
    lock.load()
    original_config = deepcopy(config)
    original_lock = deepcopy(lock.data)
    docker = FakeDockerForApply()
    storage = StorageManager(context, config, CommandRunner(dry_run=True))
    hooks = FakeHooksForApply(context, config)
    backup = FakeBackup(config)

    with StateStore(context.paths.state_db) as state:
        original_upsert = state.upsert_application

        def fail_after_state_write(app_id: str, **kwargs) -> None:
            original_upsert(app_id, **kwargs)
            raise RuntimeError("fallo durante el commit")

        state.upsert_application = fail_after_state_write  # type: ignore[method-assign]
        executor = ApplicationExecutor(
            context,
            config_store,
            config,
            catalog,
            state,
            lock,
            CommandRunner(dry_run=True),
            docker,  # type: ignore[arg-type]
            storage,
            hooks,  # type: ignore[arg-type]
            FakeHealth(),  # type: ignore[arg-type]
            backup,  # type: ignore[arg-type]
            service_factory=lambda updated: (
                StorageManager(context, updated, CommandRunner(dry_run=True)),
                FakeHooksForApply(context, updated),
                FakeHealth(),
                FakeBackup(updated),
            ),
        )
        executor._check_ports = lambda _app_id: None  # type: ignore[method-assign]
        operation = state.begin_operation("apply")
        with pytest.raises(RuntimeError, match="fallo durante el commit"):
            executor.apply_one(operation, _plan_item("lubelogger"))

        assert state.application("lubelogger") is None
        assert config_store.load() == original_config
        assert lock.load() == original_lock
        assert not (context.paths.secrets_dir / "lubelogger.env").exists()
        assert not (Path(config["local_root"]) / "lubelogger").exists()


class StaticRunDocker(DockerService):
    def __init__(self, output: str) -> None:
        self.output = output

    def run(self, args: list[str], **_kwargs) -> CommandResult:
        return CommandResult(tuple(args), 0, self.output, "", 0.0)


def test_image_lock_selects_digest_for_requested_repository() -> None:
    digests = [
        "registry.example/other/nginx@sha256:wrong",
        "docker.io/library/nginx@sha256:right",
    ]
    docker = StaticRunDocker(f"{json.dumps(digests)}|sha256:image")
    record = docker.image_record("nginx:1.27")
    assert record["resolved"] == "docker.io/library/nginx@sha256:right"


def test_restic_restore_rejects_multiple_manifests(tmp_path: Path) -> None:
    class Restic:
        def restore(self, _snapshot: str, target: Path) -> Path:
            for name in ("first", "second"):
                root = target / name
                root.mkdir(parents=True)
                (root / "manifest.json").write_text("{}", encoding="utf-8")
            return target

    manager = object.__new__(BackupManager)
    manager.restic = Restic()  # type: ignore[attr-defined]
    manager.verify = lambda _path: {}  # type: ignore[method-assign]
    with pytest.raises(BackupError, match="ambigua"):
        manager.materialize("restic:abcdef12", tmp_path / "restore")


def test_runtime_ignores_environment_paths_and_rejects_outside_release(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("HOMELAB_RUNTIME_BASE", str(tmp_path / "malicious-base"))
    monkeypatch.setenv("HOMELAB_RUNTIME_BIN", str(tmp_path / "malicious-bin"))
    context = AppContext.build(ROOT, dry_run=True)
    default_manager = RuntimeManager(context, CommandRunner(dry_run=True))
    assert default_manager.base == DEFAULT_RUNTIME_BASE
    assert default_manager.binary == DEFAULT_RUNTIME_BINARY

    manager = RuntimeManager(
        context,
        CommandRunner(dry_run=True),
        base=tmp_path / "runtime",
        binary=tmp_path / "bin" / "homelab",
    )
    with pytest.raises(CommandError, match="fuera del directorio de releases"):
        manager._release_path(tmp_path / "outside")


class FakePiHole:
    def __init__(self) -> None:
        self.records = ["192.168.1.20 old.example.test", "192.168.1.30 manual.example.test"]

    def list_local_records(self) -> list[str]:
        return list(self.records)

    def reconcile(self, desired, previously_managed) -> None:
        managed = set(previously_managed) | {item.domain for item in desired}
        retained = [line for line in self.records if not (set(line.split()[1:]) & managed)]
        self.records = retained + [f"{item.address} {item.domain}" for item in desired]

    def replace_local_records(self, records: list[str]) -> None:
        self.records = list(records)


class FakeNpm:
    def __init__(self) -> None:
        self.hosts: dict[int, dict[str, Any]] = {
            10: {
                "id": 10,
                "domain_names": ["old.example.test"],
                "forward_scheme": "http",
                "forward_host": "demo",
                "forward_port": 8080,
                "allow_websocket_upgrade": False,
                "advanced_config": "",
                "certificate_id": 0,
            }
        }
        self.next_id = 11
        self.closed = False

    def authenticate(self, _email: str, _password: str) -> None:
        pass

    def check_schema(self) -> None:
        pass

    def list_proxy_hosts(self) -> list[dict[str, Any]]:
        return [deepcopy(item) for item in self.hosts.values()]

    def list_certificates(self) -> list[dict[str, Any]]:
        return []

    def dns_providers(self) -> list[dict[str, Any]]:
        return []

    def update_proxy_host(self, remote_id: int, request) -> dict[str, Any]:
        item = {
            "id": remote_id,
            "domain_names": [request.domain],
            "forward_scheme": request.scheme,
            "forward_host": request.forward_host,
            "forward_port": request.forward_port,
            "allow_websocket_upgrade": request.websocket,
            "advanced_config": request.advanced,
            "certificate_id": request.certificate_id,
        }
        self.hosts[remote_id] = item
        return deepcopy(item)

    def create_proxy_host(self, request) -> dict[str, Any]:
        remote_id = self.next_id
        self.next_id += 1
        return self.update_proxy_host(remote_id, request)

    def delete_proxy_host(self, remote_id: int) -> None:
        self.hosts.pop(remote_id, None)

    def delete_certificate(self, _certificate_id: int) -> None:
        pass

    def restore_proxy_host(self, remote_id: int, item: dict[str, Any]) -> dict[str, Any]:
        restored = deepcopy(item)
        restored["id"] = remote_id
        self.hosts[remote_id] = restored
        return deepcopy(restored)

    def recreate_proxy_host(self, item: dict[str, Any]) -> dict[str, Any]:
        remote_id = self.next_id
        self.next_id += 1
        restored = deepcopy(item)
        restored["id"] = remote_id
        self.hosts[remote_id] = restored
        return deepcopy(restored)

    def close(self) -> None:
        self.closed = True


class FailingOnceDomainHooks:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.failed = False

    def run(self, _app_id: str, hook: str, **_kwargs) -> None:
        if hook == "post_domain" and not self.failed:
            self.failed = True
            raise CommandError("fallo posterior al cambio de dominio")


class FakeDomainBackup:
    runner = CommandRunner(dry_run=True)

    def create(self, _app_id: str, **_kwargs) -> dict[str, str]:
        return {"backup_id": "backup-domain", "path": "/tmp/backup-domain"}


class FakeSecrets:
    def get(self, _app_id: str, _key: str, _length: int) -> str:
        return "secret"


def test_domain_failure_restores_pihole_npm_state_and_operation(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    context = AppContext.build(ROOT)
    context.paths.prepare()
    local_root = home / "dockers"
    proxy = SimpleNamespace(
        enabled=True,
        default_access="lan",
        host="demo",
        port=8080,
        scheme="http",
        websocket=False,
    )
    module = SimpleNamespace(
        id="demo",
        name="Demo",
        module_dir=tmp_path / "module",
        proxy=proxy,
        capabilities=CapabilitiesDefinition(False, True, False, False, False),
    )
    module.module_dir.mkdir()

    class DomainCatalog:
        modules = {"demo": module}

        def get(self, app_id: str):
            return self.modules[app_id]

    config = default_config("tester", home)
    config["local_root"] = str(local_root)
    config["network"].update({"server_ip": "192.168.1.20", "lan_subnet": "192.168.1.0/24"})
    config["apps"]["demo"] = {
        "selected": True,
        "version": "1.0",
        "domain": "new.example.test",
        "access": "lan",
        "uses_nas": False,
        "storage_paths": {},
    }
    config_store = ConfigStore(context.paths.config_file, "tester", home)
    config_store.save(config)
    pihole = FakePiHole()
    npm = FakeNpm()
    hooks = FailingOnceDomainHooks(config)
    old_report = local_root / "CONFIGURACION-DOMINIOS.md"
    old_proxy_doc = local_root / "demo" / "PROXY-HOSTS.md"
    old_proxy_doc.parent.mkdir(parents=True)
    old_report.write_text("old report\n", encoding="utf-8")
    old_proxy_doc.write_text("old proxy doc\n", encoding="utf-8")

    with StateStore(context.paths.state_db) as state:
        for app_id in ("nginx-proxy-manager", "pihole", "demo"):
            state.upsert_application(
                app_id,
                version="1.0",
                enabled=True,
                uses_nas=False,
                module_schema=1,
                module_checksum="checksum",
                storage_paths={},
                image_lock=[],
            )
        state.set_managed_dns("old.example.test", "demo", "192.168.1.20")
        state.set_managed_proxy("demo", "old.example.test", 10, None)
        manager = DomainManager(
            context,
            config_store,
            config,
            DomainCatalog(),  # type: ignore[arg-type]
            state,
            SimpleNamespace(),  # type: ignore[arg-type]
            FakeSecrets(),  # type: ignore[arg-type]
            hooks,  # type: ignore[arg-type]
            FakeDomainBackup(),  # type: ignore[arg-type]
            pihole_factory=lambda: pihole,  # type: ignore[arg-type]
            npm_factory=lambda: npm,  # type: ignore[arg-type]
        )

        with pytest.raises(CommandError, match="fallo posterior"):
            manager.apply()

        assert pihole.records == [
            "192.168.1.20 old.example.test",
            "192.168.1.30 manual.example.test",
        ]
        assert npm.hosts[10]["domain_names"] == ["old.example.test"]
        assert state.managed_dns()["old.example.test"]["address"] == "192.168.1.20"
        assert state.managed_proxy_hosts()["demo"]["remote_id"] == 10
        operation = state.db.execute(
            "SELECT status,rollback_status FROM operations WHERE command='domains' ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        assert operation and tuple(operation) == ("failed", "succeeded")

    assert old_report.read_text(encoding="utf-8") == "old report\n"
    assert old_proxy_doc.read_text(encoding="utf-8") == "old proxy doc\n"
    assert npm.closed is True


def test_stop_does_not_change_applied_state_when_compose_fails(tmp_path: Path) -> None:
    class FailingDocker:
        def compose(self, _app_dir: Path, _args: list[str], **_kwargs) -> CommandResult:
            return CommandResult(("docker", "compose", "stop"), 1, "", "fallo docker", 0.0)

    class AppliedState:
        changed = False

        def set_application_enabled(self, _app_id: str, _enabled: bool) -> None:
            self.changed = True

    executor = object.__new__(ApplicationExecutor)
    executor.config = {"local_root": str(tmp_path)}
    executor.docker = FailingDocker()
    executor.state = AppliedState()
    (tmp_path / "demo").mkdir()

    with pytest.raises(Exception, match="fallo docker"):
        executor.stop("demo")
    assert executor.state.changed is False


def test_storage_cleanup_rejects_symlink_components(tmp_path: Path) -> None:
    from homelab.errors import RollbackError

    local_root = tmp_path / "dockers"
    outside = tmp_path / "outside"
    local_root.mkdir()
    outside.mkdir()
    (local_root / "linked").symlink_to(outside, target_is_directory=True)
    executor = object.__new__(ApplicationExecutor)
    executor.config = {
        "local_root": str(local_root),
        "storage": {"nas_root": ""},
    }

    with pytest.raises(RollbackError, match="enlaces simbólicos"):
        executor._trusted_storage_path(local_root / "linked" / "data")


def test_partially_succeeded_operation_is_resumable(tmp_path: Path) -> None:
    with StateStore(tmp_path / "state.db") as state:
        operation_id = state.begin_operation("apply")
        state.finish_operation(operation_id, "partially_succeeded")
        operation = state.resumable_operation("apply")
        assert operation is not None
        assert operation["operation_id"] == operation_id
        assert operation["status"] == "partially_succeeded"
