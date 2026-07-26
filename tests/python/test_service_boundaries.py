from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from homelab.catalog import Catalog
from homelab.config import default_config
from homelab.context import AppContext
from homelab.errors import CommandError, DockerError, HealthcheckError, MissingDependencyError, ValidationError
from homelab.integrations.duckdns import DuckDnsClient
from homelab.integrations.http import HttpClient
from homelab.integrations.pihole import DnsRecord, PiHoleClient
from homelab.models import (
    ApplicationPlan,
    ExecutionPlan,
    InstalledApplication,
    NasState,
    OperationRecord,
    OperationStep,
)
from homelab.operations.health import HealthChecker
from homelab.operations.hooks import HookExecutor
from homelab.operations.nas_watch import NasWatcher
from homelab.runner import CommandResult
from homelab.services.docker import DockerService
from homelab.services.secrets import SecretStore
from homelab.storage import NasStatus
from homelab.use_cases import (
    ApplyRequest,
    ApplyUseCase,
    OperationsRequest,
    OperationsUseCase,
    PlanRequest,
    PlanUseCase,
)

ROOT = Path(__file__).resolve().parents[2]


def _result(returncode: int = 0, stdout: str = "", stderr: str = "") -> CommandResult:
    return CommandResult((), returncode, stdout, stderr, 0.0)


def _context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppContext:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USER", "tester")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    context = AppContext.build(ROOT)
    context.paths.prepare()
    return context


class _SequenceRunner:
    def __init__(self, results: list[CommandResult]) -> None:
        self.results = results
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def run(self, args: list[str], **kwargs: Any) -> CommandResult:
        self.calls.append((args, kwargs))
        return self.results.pop(0) if self.results else _result()


def test_hook_environment_validates_features_and_optional_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(tmp_path, monkeypatch)
    catalog = Catalog(ROOT / "apps").load()
    config = default_config("tester", tmp_path)
    config["apps"]["pihole"] = {
        "selected": True,
        "version": "1",
        "domain": "dns.test",
        "access": "lan",
        "uses_nas": False,
        "storage_paths": {"etc": "/srv/pihole"},
        "features": ["dhcp"],
    }
    runner = _SequenceRunner([])
    hooks = HookExecutor(context, config, catalog, cast(Any, runner))

    env = hooks.environment(
        "pihole",
        version="1",
        app_dir=tmp_path / "pihole",
        storage_paths={"config": "/srv/pihole", "dnsmasq": "/srv/dnsmasq"},
        backup_tmp=tmp_path / "backup",
        backup_external_file=tmp_path / "external.tsv",
        restore_source=tmp_path / "source",
        restore_snapshot_root=tmp_path / "snapshot",
    )

    assert env["APP_DOMAIN"] == "dns.test"
    assert env["HOMELAB_APP_FEATURES_JSON"] == '["dhcp"]'
    assert env["STORAGE_PIHOLE_CONFIG_PATH"] == "/srv/pihole"
    assert env["BACKUP_TMP"].endswith("backup")
    assert env["RESTORE_SNAPSHOT_ROOT"].endswith("snapshot")

    config["apps"]["pihole"]["features"] = ["root-shell"]
    with pytest.raises(ValidationError, match="no soportadas"):
        hooks.environment(
            "pihole", version="1", app_dir=tmp_path, storage_paths={"config": "/srv/pihole", "dnsmasq": "/srv/dnsmasq"}
        )


def test_hook_retry_success_skip_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(tmp_path, monkeypatch)
    catalog = Catalog(ROOT / "apps").load()
    config = default_config("tester", tmp_path)
    config["apps"]["pihole"] = {"selected": True, "features": []}
    monkeypatch.setattr("homelab.operations.hooks.time.sleep", lambda _seconds: None)

    runner = _SequenceRunner([_result(20, stderr="retry"), _result(10)])
    hooks = HookExecutor(context, config, catalog, cast(Any, runner))
    hooks.run("pihole", "pre_apply", version="1", app_dir=tmp_path, storage_paths={"config": "/srv/pihole", "dnsmasq": "/srv/dnsmasq"})
    assert len(runner.calls) == 2

    hooks.run("immich", "post_domain", version="1", app_dir=tmp_path, storage_paths={})
    failing = _SequenceRunner([_result(20, stderr="still bad")] * 3)
    hooks = HookExecutor(context, config, catalog, cast(Any, failing))
    with pytest.raises(CommandError, match="código 20") as captured:
        hooks.run("pihole", "pre_apply", version="1", app_dir=tmp_path, storage_paths={"config": "/srv/pihole", "dnsmasq": "/srv/dnsmasq"})
    assert captured.value.retryable is True


class _HealthState:
    def __init__(self) -> None:
        self.records: list[tuple[Any, ...]] = []

    def record_health(self, *args: Any) -> None:
        self.records.append(args)


class _HealthDocker:
    def __init__(self, states: list[list[dict[str, str]]]) -> None:
        self.states = states

    def container_states(self, _app_dir: Path) -> list[dict[str, str]]:
        return self.states.pop(0) if self.states else []


class _HealthHooks:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0

    def run(self, *args: Any, **kwargs: Any) -> None:
        self.calls += 1
        if self.error:
            raise self.error


def test_health_checker_compose_and_hook_strategies(monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = Catalog(ROOT / "apps").load()
    state = _HealthState()
    docker = _HealthDocker(
        [[{"name": "demo", "status": "starting", "health": "starting"}], [{"name": "demo", "status": "running", "health": "healthy"}]]
    )
    ticks = iter([0.0, 0.0, 1.0, 1.0, 1.0])
    monkeypatch.setattr("homelab.operations.health.time.monotonic", lambda: next(ticks, 1.0))
    monkeypatch.setattr("homelab.operations.health.time.sleep", lambda _seconds: None)
    checker = HealthChecker(catalog, cast(Any, docker), cast(Any, _HealthHooks()), cast(Any, state), {})
    checker.wait("immich", Path("/tmp/app"), "1", {})
    assert state.records[-1][2] == "healthy"

    unhealthy = _HealthDocker([[{"name": "demo", "status": "exited", "health": "none"}]])
    checker = HealthChecker(catalog, cast(Any, unhealthy), cast(Any, _HealthHooks()), cast(Any, state), {})
    with pytest.raises(HealthcheckError, match="exited"):
        checker._compose(Path("/tmp/app"))
    assert checker._compose(Path("/tmp/empty")) == (False, "No hay contenedores")

    hook_state = _HealthState()
    checker = HealthChecker(catalog, cast(Any, _HealthDocker([])), cast(Any, _HealthHooks()), cast(Any, hook_state), {})
    ticks = iter([0.0, 0.0, 0.1])
    monkeypatch.setattr("homelab.operations.health.time.monotonic", lambda: next(ticks, 0.1))
    checker.wait("pihole", Path("/tmp/app"), "1", {})
    assert hook_state.records[-1][1] == "hook"


def test_pihole_client_parses_reconciles_and_rejects_errors() -> None:
    docker = _SequenceRunner([_result(stdout='prefix ["192.0.2.1 old.test", "192.0.2.2 keep.test"] suffix')])
    client = PiHoleClient(cast(Any, docker))
    assert client.list_local_records() == ["192.0.2.1 old.test", "192.0.2.2 keep.test"]

    docker.results = [_result(stdout='["192.0.2.1 old.test", "192.0.2.2 keep.test"]'), _result(), _result()]
    client.reconcile([DnsRecord("192.0.2.10", "new.test")], {"old.test"})
    payload = docker.calls[-2][0][-1]
    assert json.loads(payload) == ["192.0.2.2 keep.test", "192.0.2.10 new.test"]

    docker.results = [_result(returncode=1)]
    with pytest.raises(CommandError, match="leer"):
        client.list_local_records()
    docker.results = [_result(stdout="sin lista")]
    assert client.list_local_records() == []


def test_duckdns_token_and_update_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = DuckDnsClient(tmp_path / "missing")
    with pytest.raises(CommandError, match="No existe"):
        missing.token()

    token_file = tmp_path / "token"
    token_file.write_text("bad token!", encoding="utf-8")
    client = DuckDnsClient(token_file)
    with pytest.raises(ValidationError, match="caracteres"):
        client.token()

    token_file.write_text("valid_token", encoding="utf-8")
    with pytest.raises(ValidationError, match="DuckDNS"):
        client.update("example.com")
    with pytest.raises(ValidationError, match="Etiqueta"):
        client.update("bad_label!.duckdns.org")

    responses: list[str] = ["OK", "KO"]

    class FakeHttp:
        def __init__(self, **kwargs: Any) -> None:
            self.closed = False

        def request(self, *args: Any, **kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(text=responses.pop(0))

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr("homelab.integrations.duckdns.HttpClient", FakeHttp)
    client.update("demo.duckdns.org", txt="verify")
    with pytest.raises(CommandError, match="rechazado"):
        client.update("demo.duckdns.org")


class _HttpResponse:
    def __init__(self, status: int, text: str = "", headers: dict[str, str] | None = None) -> None:
        self.status_code = status
        self.text = text
        self.headers = headers or {}


class _HttpTransport:
    def __init__(self, results: list[object]) -> None:
        self.results = results
        self.calls = 0

    def request(self, *args: Any, **kwargs: Any) -> _HttpResponse:
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return cast(_HttpResponse, result)

    def close(self) -> None:
        return None


def test_http_request_retries_and_structured_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    client = object.__new__(HttpClient)
    client.base_url = "https://example.test"
    client.timeout = 1.0
    client.logger = None
    client.client = _HttpTransport([_HttpResponse(500), _HttpResponse(200, "ok")])
    monkeypatch.setattr("homelab.integrations.http.time.sleep", lambda _seconds: None)
    assert client.request("GET", "/x", retries=1).text == "ok"

    client.client = _HttpTransport([_HttpResponse(429, headers={"Retry-After": "1"}), _HttpResponse(200)])
    assert client.request("GET", "/x", retries=1).status_code == 200

    client.client = _HttpTransport([_HttpResponse(403, "token=secret")])
    with pytest.raises(CommandError, match="HTTP 403"):
        client.request("GET", "/x")

    client.client = _HttpTransport([httpx.ConnectError("offline")])
    with pytest.raises(CommandError, match="Error HTTP") as captured:
        client.request("GET", "/x", retries=0)
    assert captured.value.retryable is True


def test_docker_service_commands_network_images_and_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = _SequenceRunner([])
    service = DockerService(cast(Any, runner))
    monkeypatch.setattr("homelab.services.docker.shutil.which", lambda _name: None)
    with pytest.raises(MissingDependencyError):
        service.command()

    monkeypatch.setattr("homelab.services.docker.shutil.which", lambda _name: "/usr/bin/docker")
    runner.results = [_result(returncode=1)]
    assert service.command() == ["sudo", "docker"]
    runner.results = [_result()]
    assert service.command() == ["docker"]

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "compose.features.yaml").touch()
    (app_dir / "compose.lock.yaml").touch()
    assert service.compose_files(app_dir) == [
        "-f", "compose.yaml", "-f", "compose.features.yaml", "-f", "compose.lock.yaml"
    ]

    service.run = lambda args, **kwargs: _result(stdout='[{"IPAM":{"Config":[{"Subnet":"10.0.0.0/24"}]}}]')  # type: ignore[method-assign]
    service.ensure_network("proxy", "10.0.0.0/24")
    with pytest.raises(DockerError, match="se esperaba"):
        service.ensure_network("proxy", "10.1.0.0/24")

    service.run = lambda args, **kwargs: _result(returncode=1) if args[:2] == ["network", "inspect"] else _result()  # type: ignore[method-assign]
    service.ensure_network("proxy", "10.0.0.0/24")

    outputs = {
        "repo:1": '["repo@sha256:aaa","other@sha256:bbb"]|sha256:id',
        "bad:1": 'not-json|sha256:bad',
    }
    service.run = lambda args, **kwargs: _result(stdout=outputs.get(args[2], ""))  # type: ignore[method-assign]
    assert service.image_record("repo:1")["resolved"] == "repo@sha256:aaa"
    assert service.image_record("bad:1")["resolved"] == "bad:1"

    service.compose = lambda app, args, **kwargs: _result(stdout="c1 c2")  # type: ignore[method-assign]
    states = iter([_result(stdout="/one|running|healthy"), _result(returncode=1)])
    service.run = lambda args, **kwargs: next(states)  # type: ignore[method-assign]
    assert service.container_states(app_dir) == [
        {"id": "c1", "name": "one", "status": "running", "health": "healthy"}
    ]


def test_secret_store_atomic_values_and_newline_rejection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SecretStore(tmp_path / "secrets")
    monkeypatch.setattr("homelab.services.secrets.secrets.token_urlsafe", lambda _length: "x" * 100)
    generated = store.get("demo", "PASSWORD", 12)
    assert generated == "x" * 12
    assert store.get("demo", "PASSWORD", 12) == generated
    store.set("demo", "USER", "admin")
    assert store.read("demo") == {"PASSWORD": generated, "USER": "admin"}
    with pytest.raises(Exception, match="saltos"):
        store.set("demo", "BAD", "line1\nline2")
    secret_path = store.path("linked")
    target = tmp_path / "target"
    target.write_text("A=B\n", encoding="utf-8")
    secret_path.symlink_to(target)
    with pytest.raises(Exception, match="simbólicamente"):
        store.read("linked")


class _NasState:
    def __init__(self) -> None:
        self.metadata: dict[str, str] = {}
        self.current = NasState(True, None, None, ())
        self.installed = (
            InstalledApplication(
                app_id="demo",
                version="1",
                enabled=True,
                uses_nas=True,
                module_schema=1,
                module_checksum="checksum",
                storage_paths={},
                image_lock=(),
                installed_at=None,
                updated_at=None,
            ),
        )
        self.updates: list[tuple[bool, list[str], str]] = []

    def nas_record(self) -> NasState:
        return self.current

    def get_metadata(self, key: str, default: str = "") -> str:
        return self.metadata.get(key, default)

    def set_metadata(self, key: str, value: str) -> None:
        self.metadata[key] = value

    def installed_applications(self) -> tuple[InstalledApplication, ...]:
        return self.installed

    def update_nas(self, available: bool, stopped: list[str], detail: str) -> None:
        self.current = NasState(available, None, None, tuple(stopped))
        self.updates.append((available, stopped, detail))


class _NasCatalog:
    modules = {"demo": object()}

    def topological_order(self, selected: Any) -> list[str]:
        return list(selected)


class _NasDocker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.running = True

    def project_running(self, _path: Path) -> bool:
        return self.running

    def compose(self, _path: Path, args: list[str], **kwargs: Any) -> CommandResult:
        self.calls.append(args)
        return _result()


class _NasStorage:
    def __init__(self, available: bool) -> None:
        self.status = NasStatus(available, Path("/mnt/nas"), "nfs", "ok" if available else "down")

    def nas_status(self) -> NasStatus:
        return self.status


class _NasHealth:
    def wait(self, *args: Any, **kwargs: Any) -> None:
        return None


def test_nas_watcher_debounces_stop_and_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(tmp_path, monkeypatch)
    config = default_config("tester", tmp_path)
    config["storage"]["nas_mount"] = "/mnt/nas"
    config["local_root"] = str(tmp_path / "apps")
    state = _NasState()
    docker = _NasDocker()
    storage = _NasStorage(False)
    watcher = NasWatcher(
        context, config, cast(Any, _NasCatalog()), cast(Any, state), cast(Any, docker), cast(Any, storage), cast(Any, _NasHealth())
    )

    watcher._check_locked()
    assert state.updates == []
    watcher._check_locked()
    assert state.updates[-1] == (False, ["demo"], "down")
    assert ["stop"] in docker.calls

    storage.status = NasStatus(True, Path("/mnt/nas"), "nfs", "ok")
    watcher._check_locked()
    watcher._check_locked()
    assert state.updates[-1] == (True, [], "ok")
    assert ["up", "-d", "--remove-orphans"] in docker.calls


class _FakePlanner:
    def __init__(self, plan: ExecutionPlan) -> None:
        self.plan = plan

    def build(self) -> ExecutionPlan:
        return self.plan

    def as_dict(self, plan: ExecutionPlan) -> dict[str, Any]:
        return plan.as_dict()


class _FakeCoordinator:
    def __init__(self) -> None:
        self.resumed: list[str] = []
        self.rolled_back: list[str] = []

    def resume(self, operation_id: str) -> str | None:
        self.resumed.append(operation_id)
        return "op-resumed"

    def rollback(self, operation_id: str) -> str:
        self.rolled_back.append(operation_id)
        return "op-rollback"


class _FakeExecutor:
    def __init__(self) -> None:
        self.plans: list[ExecutionPlan] = []

    def execute(self, plan: ExecutionPlan) -> str:
        self.plans.append(plan)
        return "op-applied"


@contextmanager
def _maintenance(_seconds: int):
    yield object()


def test_use_cases_are_console_free_and_return_typed_results(tmp_path: Path) -> None:
    plan = ExecutionPlan(
        applications=(
            ApplicationPlan(
                app_id="demo",
                name="Demo",
                action="install",
                current_version=None,
                target_version="1",
                dependencies=(),
                storage=(),
                domain=None,
            ),
        ),
        generated_at="2026-07-25T00:00:00Z",
        plan_id="plan-1",
    )
    plan_result = PlanUseCase(cast(Any, _FakePlanner(plan))).execute(
        PlanRequest(save_to=tmp_path / "plan.json")
    )
    assert plan_result.saved_to.is_file()  # type: ignore[union-attr]

    coordinator = _FakeCoordinator()
    executor = _FakeExecutor()
    events: list[str] = []
    apply = ApplyUseCase(
        coordinator=cast(Any, coordinator),
        executor_factory=lambda: cast(Any, executor),
        maintenance=_maintenance,
        reload_runtime=lambda: events.append("reload"),
        post_apply=lambda: events.append("post"),
    )
    assert apply.execute(ApplyRequest(plan=plan)).operation_id == "op-applied"
    assert events == ["reload", "post"]
    assert apply.execute(ApplyRequest(resume_operation_id="latest")).resumed is True
    with pytest.raises(ValueError):
        apply.execute(ApplyRequest())


class _OperationState:
    def __init__(self) -> None:
        self.record = OperationRecord("op-1", "apply", "succeeded", "now")
        self.step = OperationStep("op-1", "demo", "commit", "succeeded", "", "now")

    def operations(self, **kwargs: Any) -> list[OperationRecord]:
        return [self.record]

    def operation(self, operation_id: str) -> OperationRecord | None:
        return self.record if operation_id == "op-1" else None

    def operation_steps(self, operation_id: str) -> list[OperationStep]:
        return [self.step]


def test_operations_use_case_list_show_resume_and_rollback() -> None:
    state = _OperationState()
    coordinator = _FakeCoordinator()
    reloaded: list[bool] = []
    use_case = OperationsUseCase(
        state=cast(Any, state),
        coordinator=cast(Any, coordinator),
        maintenance=_maintenance,
        reload_runtime=lambda: reloaded.append(True),
    )
    assert use_case.execute(OperationsRequest("list")).records == (state.record,)
    shown = use_case.execute(OperationsRequest("show", operation_id="op-1"))
    assert shown.record == state.record and shown.steps == (state.step,)
    with pytest.raises(ValidationError):
        use_case.execute(OperationsRequest("show", operation_id="missing"))
    assert use_case.execute(OperationsRequest("resume", operation_id="latest")).created_operation_id == "op-resumed"
    assert use_case.execute(OperationsRequest("rollback", operation_id="op-1")).created_operation_id == "op-rollback"
    assert reloaded == [True]
