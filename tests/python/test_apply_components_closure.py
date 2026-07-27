from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.config import default_config
from homelab.errors import ConflictError, DockerError, RollbackError
from homelab.models import ApplicationPlan, ExecutionPlan, InstalledApplication, PlanPreconditions
from homelab.operations.apply import ApplicationExecutor
from homelab.operations.apply.compensation import CompensationError
from homelab.operations.apply.context import ApplyTransaction
from homelab.operations.apply.pipeline import run_apply_pipeline
from homelab.runner import CommandResult


def plan(action="install", app_id="demo", current=None, target="2.0") -> ApplicationPlan:
    return ApplicationPlan(app_id, "Demo", action, current, target, (), (), None)


def installed(app_id="demo") -> InstalledApplication:
    return InstalledApplication(
        app_id=app_id,
        version="1.0",
        enabled=True,
        uses_nas=False,
        module_schema=1,
        module_checksum="old",
        storage_paths={"data": "/data"},
        image_lock=(),
        installed_at=None,
        updated_at=None,
    )


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.fail_step = False

    def add(self, name, value=None):
        self.calls.append((name, value))

    def step(self, *args):
        self.add("step", args)
        if self.fail_step:
            raise RuntimeError("step failed")

    def begin_operation(self, *args, **kwargs):
        self.add("begin", (args, kwargs))
        return "op"

    def finish_operation(self, *args, **kwargs):
        self.add("finish", (args, kwargs))

    def set_application_enabled(self, app_id, enabled):
        self.add("enabled", (app_id, enabled))

    def installed_application(self, app_id):
        self.add("installed", app_id)
        return getattr(self, "installed_value", None)

    def restore_application(self, app_id, value):
        self.add("restore-app", (app_id, value))

    def upsert_application(self, app_id, **kwargs):
        self.add("upsert", (app_id, kwargs))


def bare(tmp_path: Path) -> ApplicationExecutor:
    executor = object.__new__(ApplicationExecutor)
    executor.context = SimpleNamespace(
        source_root=tmp_path,
        non_interactive=False,
        paths=SimpleNamespace(
            state_dir=tmp_path / "state",
            secrets_dir=tmp_path / "secrets",
            locks_dir=tmp_path / "locks",
        ),
    )
    executor.context.paths.state_dir.mkdir(parents=True)
    executor.context.paths.secrets_dir.mkdir(parents=True)
    executor.config = default_config("tester", tmp_path)
    executor.config["local_root"] = str(tmp_path / "apps")
    executor.config["storage"]["nas_root"] = str(tmp_path / "nas")
    Path(executor.config["local_root"]).mkdir()
    Path(executor.config["storage"]["nas_root"]).mkdir()
    executor.state = Recorder()
    executor.runner = Recorder()
    executor.logger = None
    executor.catalog = SimpleNamespace()
    executor.version_lock = SimpleNamespace(data={"apps": {}}, save=lambda value: None)
    executor.config_store = SimpleNamespace(save=lambda value: None, update=lambda mutate: mutate(executor.config.copy()))
    executor.docker = SimpleNamespace()
    executor.storage = SimpleNamespace()
    executor.hooks = SimpleNamespace()
    executor.health = SimpleNamespace()
    executor.backup = SimpleNamespace()
    return executor


def test_compensation_and_pipeline() -> None:
    assert CompensationError("rollback", "fallo").phase == "rollback"
    calls: list[int] = []
    tx = object()
    run_apply_pipeline(tx, (lambda value: calls.append(1 if value is tx else 0), lambda _: calls.append(2)))
    assert calls == [1, 2]


def test_default_service_builder_and_reload(tmp_path: Path, monkeypatch) -> None:
    executor = bare(tmp_path)
    built = (object(), object(), object(), object())
    monkeypatch.setattr(
        "homelab.operations.apply.executor.build_apply_services",
        lambda *args: built,
    )
    result = executor._build_default_services(executor.config)
    assert result == built
    executor._service_factory = lambda snapshot: built
    executor._reload_services(executor.config)
    assert (executor.storage, executor.hooks, executor.health, executor.backup) == built


def test_ensure_runtime_all_paths(tmp_path: Path) -> None:
    executor = bare(tmp_path)
    states = iter((False, True))
    docker_calls: list[object] = []
    executor.docker = SimpleNamespace(
        info_ok=lambda: next(states),
        ensure_network=lambda *args: docker_calls.append(args),
    )
    executor.runner.run = lambda *args, **kwargs: executor.runner.add("run", (args, kwargs))
    executor.ensure_runtime()
    assert executor.runner.calls[-1][1][1]["capture"] is False

    executor.context.non_interactive = True
    states = iter((False, True))
    executor.docker.info_ok = lambda: next(states)
    executor.ensure_runtime()
    assert "capture" not in executor.runner.calls[-1][1][1]

    executor.docker.info_ok = lambda: False
    with pytest.raises(DockerError, match="después"):
        executor.ensure_runtime()


def test_validate_and_execute_matrix(tmp_path: Path, monkeypatch) -> None:
    executor = bare(tmp_path)
    executor.ensure_runtime = lambda: None
    executor._validate_plan(ExecutionPlan((), "now"))

    old = PlanPreconditions("a", "b", "c", "d")
    monkeypatch.setattr(
        "homelab.operations.apply.executor.compute_plan_preconditions",
        lambda *args: PlanPreconditions("x", "b", "c", "d"),
    )
    with pytest.raises(ConflictError, match="configuración"):
        executor._validate_plan(ExecutionPlan((), "now", preconditions=old))

    executor._validate_plan = lambda value: None
    executor.stop = lambda app_id: executor.state.add("stop", app_id)
    executor.apply_one = lambda op, item: executor.state.add("apply", item.app_id)
    items = (plan("stop", "stop"), plan("unchanged", "same"), plan("install", "new"))
    full = ExecutionPlan(items, "now", preconditions=old, plan_id="p")
    assert executor.execute(full, parent_operation_id="parent", retry_of="retry") == "op"
    begin = next(value for name, value in executor.state.calls if name == "begin")
    assert begin[1]["parent_operation_id"] == "parent"

    executor.state.calls.clear()
    assert executor.execute(ExecutionPlan((), "now")) == "op"
    assert next(value for name, value in executor.state.calls if name == "begin")[1] == {}

    executor.state.calls.clear()
    executor.apply_one = lambda op, item: (_ for _ in ()).throw(RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        executor.execute(ExecutionPlan((plan(),), "now"))
    finish = next(value for name, value in executor.state.calls if name == "finish")
    assert finish[0][1] == "failed"

    executor.state.calls.clear()
    count = 0
    def fail_second(op, item):
        nonlocal count
        count += 1
        if count == 2:
            raise RollbackError("rollback")
    executor.apply_one = fail_second
    with pytest.raises(RollbackError):
        executor.execute(ExecutionPlan((plan(app_id="one"), plan(app_id="two")), "now"))
    finish = next(value for name, value in executor.state.calls if name == "finish")
    assert finish[0][1] == "partially_succeeded" and finish[1]["rollback_status"] == "failed"


def test_start_stop_pull_matrix(tmp_path: Path) -> None:
    executor = bare(tmp_path)
    executor.docker = SimpleNamespace(
        compose=lambda *args, **kwargs: CommandResult(("docker",), 0, "", "", 0),
        pull_references=lambda refs: executor.state.add("pull", tuple(refs)),
    )
    executor.health = SimpleNamespace(wait=lambda *args: executor.state.add("health", args))
    executor.catalog = SimpleNamespace(get=lambda app_id: SimpleNamespace(
        versions=SimpleNamespace(images=(SimpleNamespace(reference="repo:{version}", versioned=True),))
    ))
    executor.stop("missing")
    app_dir = Path(executor.config["local_root"]) / "demo"
    app_dir.mkdir()
    executor.stop("demo")

    executor.state.installed_value = None
    with pytest.raises(DockerError, match="no está instalado"):
        executor.start("demo")
    executor.state.installed_value = installed()
    executor.start("demo")
    executor.pull("demo", "2.0")

    executor.docker.compose = lambda *args, **kwargs: CommandResult(("docker",), 1, "", "stderr", 0)
    with pytest.raises(DockerError, match="stderr"):
        executor.stop("demo")


def test_project_snapshot_and_restore_paths(tmp_path: Path) -> None:
    executor = bare(tmp_path)
    app = Path(executor.config["local_root"]) / "demo"
    app.mkdir()
    (app / "compose.yaml").write_text("compose")
    (app / ".secrets").mkdir()
    (app / ".secrets" / "x").write_text("secret")
    snapshot = executor._snapshot_project(app)
    assert (snapshot / "compose.yaml").is_file() and (snapshot / ".secrets" / "x").is_file()

    (app / "compose.yaml").unlink()
    (app / "compose.yaml").mkdir()
    (app / "nginx-advanced.conf").symlink_to(tmp_path / "outside")
    with pytest.raises(DockerError, match="enlace simbólico gestionado"):
        executor._snapshot_project(app)
    (app / "nginx-advanced.conf").unlink()

    linked = Path(executor.config["local_root"]) / "linked"
    linked.symlink_to(app, target_is_directory=True)
    with pytest.raises(DockerError, match="directorio de aplicación"):
        executor._snapshot_project(linked)

    target = Path(executor.config["local_root"]) / "restore"
    target.mkdir()
    (target / "compose.yaml").symlink_to(tmp_path / "bad")
    (target / ".secrets").mkdir()
    (target / ".secrets" / "old").write_text("old")
    ApplicationExecutor._restore_project(snapshot, target, True)
    assert (target / "compose.yaml").read_text() == "compose"

    new_target = Path(executor.config["local_root"]) / "new"
    ApplicationExecutor._restore_project(snapshot, new_target, False)
    assert new_target.exists()  # managed content means the directory cannot be removed

    linked_target = Path(executor.config["local_root"]) / "linked-target"
    linked_target.symlink_to(target, target_is_directory=True)
    with pytest.raises(RollbackError, match="enlace simbólico"):
        ApplicationExecutor._restore_project(snapshot, linked_target, True)

    empty_snapshot = tmp_path / "empty-snapshot"
    empty_snapshot.mkdir()
    empty_target = Path(executor.config["local_root"]) / "empty-target"
    ApplicationExecutor._restore_project(empty_snapshot, empty_target, False)
    assert not empty_target.exists()


def test_secret_snapshot_restore_and_storage_trust(tmp_path: Path, monkeypatch) -> None:
    executor = bare(tmp_path)
    secret = executor.context.paths.secrets_dir / "demo.env"
    assert executor._secret_snapshot("demo") == (secret, None)
    secret.write_bytes(b"old")
    assert executor._secret_snapshot("demo")[1] == b"old"
    linked = executor.context.paths.secrets_dir / "link.env"
    linked.symlink_to(secret)
    with pytest.raises(DockerError, match="secreto enlazado"):
        executor._secret_snapshot("link")

    ApplicationExecutor._restore_secret(secret, None)
    assert not secret.exists()
    ApplicationExecutor._restore_secret(secret, b"new")
    assert secret.read_bytes() == b"new"

    local = Path(executor.config["local_root"])
    assert executor._trusted_storage_path(local / "demo" / "data") == (local / "demo" / "data").absolute()
    nas = Path(executor.config["storage"]["nas_root"])
    assert executor._trusted_storage_path(nas / "demo") == (nas / "demo").absolute()
    with pytest.raises(RollbackError, match="fuera"):
        executor._trusted_storage_path(tmp_path / "outside")
    with pytest.raises(RollbackError, match="fuera"):
        executor._trusted_storage_path(local)

    symlink = local / "symlink"
    symlink.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(RollbackError, match="enlaces simbólicos"):
        executor._trusted_storage_path(symlink / "data")

    existing_dir = local / "remove-dir"
    existing_dir.mkdir()
    (existing_dir / "x").write_text("x")
    existing_file = local / "remove-file"
    existing_file.write_text("x")
    kept = local / "kept"
    kept.mkdir()
    executor._cleanup_new_storage({str(existing_dir): False, str(existing_file): False, str(kept): True})
    assert not existing_dir.exists() and not existing_file.exists() and kept.exists()

    linked_storage = local / "linked-storage"
    linked_storage.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(executor, "_trusted_storage_path", lambda path: linked_storage)
    with pytest.raises(RollbackError, match="enlazado"):
        executor._cleanup_new_storage({str(local / "anything"): False})


def test_check_ports_and_configure(tmp_path: Path, monkeypatch) -> None:
    executor = bare(tmp_path)
    module_dir = tmp_path / "module"
    module_dir.mkdir()
    for name, content in (("compose.yaml", "services: {}"), ("app.json", "{}"), ("versions.json", "{}"), ("nginx-advanced.conf", "x"), ("env.example", "A="), ("IMPORT_REPORT.md", "report"), ("IMPORT_SNAPSHOT.json", "{}"), ("BACKUP_STRATEGIES.json", "{}")):
        (module_dir / name).write_text(content)
    external = module_dir / "external"
    external.mkdir()
    (external / "config.yml").write_text("x: 1")
    module = SimpleNamespace(
        host_ports=(SimpleNamespace(port=0, protocol="tcp"), SimpleNamespace(port=12345, protocol="udp")),
        compose_file=module_dir / "compose.yaml",
        module_dir=module_dir,
        proxy=SimpleNamespace(enabled=True, default_access="lan"),
    )
    executor.catalog = SimpleNamespace(get=lambda app_id: module)
    executor.docker = SimpleNamespace(
        project_running=lambda app_dir: True,
        compose_unlocked=lambda *args, **kwargs: None,
    )
    executor._check_ports("demo")
    executor.docker.project_running = lambda app_dir: False

    class BusySocket:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def settimeout(self, value): pass
        def bind(self, value): raise OSError("busy")
    monkeypatch.setattr("homelab.operations.apply.executor.socket.socket", lambda *args: BusySocket())
    with pytest.raises(ConflictError, match="udp/12345"):
        executor._check_ports("demo")

    paths = {"data": str(tmp_path / "data")}
    executor.storage = SimpleNamespace(
        resolve_paths=lambda *args: (paths, True),
        prepare_paths=lambda *args: None,
    )
    captured: list[tuple] = []
    def update(mutate):
        value = {**executor.config, "apps": {}}
        result = mutate(value)
        captured.append((result,))
        return result
    executor.config_store.update = update
    executor._service_factory = lambda snapshot: (
        executor.storage,
        SimpleNamespace(run=lambda *args, **kwargs: None),
        SimpleNamespace(),
        SimpleNamespace(),
    )
    with pytest.raises(DockerError, match="no generó"):
        executor._configure("demo", "2.0")

    app_dir = Path(executor.config["local_root"]) / "demo"
    (app_dir / ".env").write_text("A=B")
    result = executor._configure("demo", "2.0")
    assert result == (app_dir, paths, True)
    assert (app_dir / "nginx-advanced.conf").is_file()
    assert (app_dir / "external/config.yml").is_file()
    assert (app_dir / "env.example").is_file()
    unsafe = external / "unsafe"
    unsafe.symlink_to(tmp_path)
    with pytest.raises(DockerError, match="enlace simbólico"):
        executor._configure("demo", "2.0")


def transaction(tmp_path: Path, *, action="install", installed_value=None) -> ApplyTransaction:
    app_dir = tmp_path / "app"
    app_dir.mkdir(exist_ok=True)
    snap = tmp_path / "snap"
    snap.mkdir(exist_ok=True)
    return ApplyTransaction(
        operation_id="op",
        plan=plan(action),
        installed=installed_value,
        config_snapshot={"x": 1},
        lock_snapshot={"apps": {}},
        secret_snapshot=(tmp_path / "secret", None),
        app_dir=app_dir,
        app_dir_existed=True,
        project_snapshot=snap,
    )


def test_apply_steps_commit_and_transactions(tmp_path: Path, monkeypatch) -> None:
    executor = bare(tmp_path)
    tx = transaction(tmp_path)
    executor._check_ports = lambda app_id: executor.state.add("ports", app_id)
    existing = tmp_path / "exists"
    existing.mkdir()
    executor.storage = SimpleNamespace(resolve_paths=lambda *args: ({"a": str(existing), "b": str(tmp_path / "new")}, False))
    executor._precheck_apply(tx)
    assert tx.storage_existence[str(existing)] is True

    module = SimpleNamespace(
        backup=SimpleNamespace(supported=True),
        checksum="checksum",
        raw={"schema_version": 4},
    )
    executor.catalog = SimpleNamespace(get=lambda app_id: module)
    executor.backup = SimpleNamespace(create=lambda *args, **kwargs: {"backup_id": "b", "path": "/b"})
    executor._create_safety_backup(tx)  # no installed => skipped
    tx.installed = installed()
    tx.plan = plan("upgrade", current="1.0")
    executor._create_safety_backup(tx)
    assert tx.safety_backup["backup_id"] == "b"
    module.backup.supported = False
    tx.safety_backup = None
    executor._create_safety_backup(tx)
    assert tx.safety_backup is None

    executor._configure = lambda app_id, version: (tx.app_dir, {"data": "/data"}, True)
    executor._configure_apply(tx)
    assert tx.uses_nas is True

    hook_calls: list[str] = []
    executor.hooks = SimpleNamespace(run=lambda app_id, hook, **kwargs: hook_calls.append(hook))
    for action, expected in (("install", ["pre_apply", "pre_install"]), ("upgrade", ["pre_apply", "pre_upgrade"]), ("reconfigure", ["pre_apply"])):
        hook_calls.clear(); tx.plan = plan(action); executor._run_pre_apply_hooks(tx); assert hook_calls == expected
    for action, expected in (("install", ["post_install", "post_apply"]), ("downgrade", ["post_upgrade", "post_apply"]), ("reconfigure", ["post_apply"])):
        hook_calls.clear(); tx.plan = plan(action); executor._run_post_apply_hooks(tx); assert hook_calls == expected

    executor.pull = lambda app_id, version: executor.state.add("pull-method", (app_id, version))
    executor.docker = SimpleNamespace(
        write_image_lock=lambda app_dir: [{"image": "locked"}],
        compose=lambda *args, **kwargs: executor.state.add("compose", (args, kwargs)),
    )
    executor._deploy_apply(tx)
    assert tx.deployment_started and tx.image_lock

    executor.health = SimpleNamespace(wait=lambda *args: executor.state.add("health", args))
    executor._healthcheck_apply(tx)

    executor.config["apps"] = {"demo": {"features": ["x"]}}
    executor.version_lock = SimpleNamespace(
        data={},
        update_app=lambda *args: executor.state.add("lock", args),
        save=lambda value: executor.state.add("save-lock", value),
    )
    executor._commit_apply(tx)
    assert any(name == "upsert" for name, _ in executor.state.calls)

    steps: list[str] = []
    for name in ("_precheck_apply", "_create_safety_backup", "_configure_apply", "_run_pre_apply_hooks", "_deploy_apply", "_healthcheck_apply", "_run_post_apply_hooks", "_commit_apply"):
        monkeypatch.setattr(executor, name, lambda value, _name=name: steps.append(_name))
    executor._execute_apply_transaction(tx)
    assert len(steps) == 8


def test_control_plane_rollback_helpers_and_apply_one(tmp_path: Path, monkeypatch) -> None:
    executor = bare(tmp_path)
    tx = transaction(tmp_path, installed_value=installed())
    executor._service_factory = lambda snapshot: (object(), object(), object(), object())
    executor.config_store.save = lambda value: executor.state.add("save-config", value)
    executor.version_lock = SimpleNamespace(data={}, save=lambda value: executor.state.add("save-lock", value))
    executor._restore_secret = lambda *args: executor.state.add("secret", args)
    executor._restore_control_plane("demo", executor.config.copy(), {}, installed(), (tmp_path / "s", None))

    executor.state.fail_step = True
    executor._record_rollback_step(tx, "running")
    executor.logger = SimpleNamespace(warning=lambda *args: executor.state.add("warning", args))
    executor._record_rollback_step(tx, "running")
    executor.state.fail_step = False

    executor._restore_safety_backup(tx)  # no safety backup
    tx.safety_backup = {"path": "/backup"}
    materialized: list[Path] = []
    executor.backup = SimpleNamespace(materialize=lambda source, root: (root / "payload", root / "snapshot"))
    executor.hooks = SimpleNamespace(run=lambda *args, **kwargs: materialized.append(kwargs["restore_source"]))
    executor._restore_safety_backup(tx)
    assert materialized

    executor.docker = SimpleNamespace(compose=lambda *args, **kwargs: executor.state.add("compose", (args, kwargs)))
    executor.health = SimpleNamespace(wait=lambda *args: executor.state.add("health", args))
    executor._restart_previous_deployment(tx)
    tx.installed = None
    executor._cleanup_new_storage = lambda value: executor.state.add("cleanup", value)
    executor._restore_project = lambda *args: executor.state.add("restore-project", args)
    executor._restart_previous_deployment(tx)

    # Successful rollback, with deployment down.
    tx.installed = installed()
    tx.deployment_started = True
    executor._restore_control_plane = lambda *args: executor.state.add("control", args)
    executor._restore_safety_backup = lambda value: executor.state.add("safety")
    executor._restart_previous_deployment = lambda value: executor.state.add("restart")
    executor._rollback_apply(tx, RuntimeError("primary"))

    # A rollback failure preserves both errors.
    executor._restore_project = lambda *args: (_ for _ in ()).throw(RuntimeError("secondary"))
    with pytest.raises(RollbackError) as captured:
        executor._rollback_apply(tx, ValueError("primary"))
    assert isinstance(captured.value.primary_error, ValueError)

    # apply_one executes and always cleans the snapshot; on primary error it rolls back.
    executor._new_apply_transaction = lambda op, item: tx
    executor._execute_apply_transaction = lambda value: None
    monkeypatch.setattr("homelab.operations.apply.executor.file_lock", lambda *args, **kwargs: __import__("contextlib").nullcontext())
    executor.apply_one("op", tx.plan)
    tx.project_snapshot.mkdir(exist_ok=True)
    executor._execute_apply_transaction = lambda value: (_ for _ in ()).throw(RuntimeError("primary"))
    executor._rollback_apply = lambda value, error: executor.state.add("rollback", str(error))
    with pytest.raises(RuntimeError):
        executor.apply_one("op", tx.plan)


def test_apply_remaining_branch_outcomes(tmp_path: Path, monkeypatch) -> None:
    executor = bare(tmp_path)
    networks: list[tuple[str, str]] = []
    executor.docker = SimpleNamespace(
        info_ok=lambda: True,
        ensure_network=lambda name, subnet: networks.append((name, subnet)),
        project_running=lambda app_dir: False,
    )
    executor.ensure_runtime()
    assert networks == [("proxy", "172.30.0.0/24")]

    same = PlanPreconditions("a", "b", "c", "d")
    monkeypatch.setattr(
        "homelab.operations.apply.executor.compute_plan_preconditions",
        lambda *args: same,
    )
    executor._validate_plan(ExecutionPlan((), "now", preconditions=same))

    executor.catalog = SimpleNamespace(get=lambda app_id: SimpleNamespace(host_ports=()))
    executor._check_ports("demo")
    executor.catalog = SimpleNamespace(
        get=lambda app_id: SimpleNamespace(host_ports=(SimpleNamespace(port=12346, protocol="tcp"),))
    )

    class FreeSocket:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def settimeout(self, value): pass
        def bind(self, value): pass
    monkeypatch.setattr("homelab.operations.apply.executor.socket.socket", lambda *args: FreeSocket())
    executor._check_ports("demo")

    local = Path(executor.config["local_root"])
    candidate = (local / "race" / "data").absolute()
    original_resolve = Path.resolve
    def outside_resolve(path, strict=False):
        if path == candidate:
            return (tmp_path / "outside-resolved").absolute()
        return original_resolve(path, strict=strict)
    monkeypatch.setattr(Path, "resolve", outside_resolve)
    with pytest.raises(RollbackError, match="fuera"):
        executor._trusted_storage_path(candidate)

    def root_resolve(path, strict=False):
        if path == candidate:
            return local.resolve(strict=False)
        return original_resolve(path, strict=strict)
    monkeypatch.setattr(Path, "resolve", root_resolve)
    with pytest.raises(RollbackError, match="fuera"):
        executor._trusted_storage_path(candidate)
