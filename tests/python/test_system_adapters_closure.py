from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.doctor import Doctor
from homelab.errors import HomelabError, LockError
from homelab.operations.nas_watch import NasWatcher
from homelab.process_execution import ProcessMonitor, ProcessRequest, ProcessTerminator
from homelab.ui.console import Ui


class FakeProcess:
    def __init__(self, *, poll_values=None, wait_errors=None, communicate_error=None):
        self.pid = 4321
        self._poll_values = iter(poll_values or [None])
        self._wait_errors = list(wait_errors or [])
        self.communicate_error = communicate_error
        self.wait_calls = 0
        self.communicate_calls = 0

    def poll(self):
        try:
            return next(self._poll_values)
        except StopIteration:
            return None

    def wait(self, timeout=None):
        self.wait_calls += 1
        if self._wait_errors:
            error = self._wait_errors.pop(0)
            if error:
                raise error
        return 0

    def communicate(self, input=None, timeout=None):
        self.communicate_calls += 1
        if self.communicate_error and self.communicate_calls == 1:
            raise self.communicate_error
        return ("out", "err")


def test_ui_all_structured_and_plain_branches(capsys) -> None:
    ui = Ui(json_output=True, defer_structured=True)
    ui.print()
    ui.print("mensaje")
    ui.info("info")
    ui.ok("ok")
    ui.warning("aviso")
    ui.error("error")
    ui.header("Título")
    ui.table(["A"], [[1]])
    ui.event("paso", {"n": 1})
    ui.finalize_success(command="status")
    ui.finalize_success(command="ignored")
    payload = capsys.readouterr().out
    assert '"ok": true' in payload and '"messages"' in payload and '"events"' in payload

    lines = Ui(json_lines=True, defer_structured=True)
    lines.event("progreso", 1)
    lines.finalize_error(HomelabError("fallo"), command="apply")
    lines.finalize_error(HomelabError("ignored"), command="apply")
    assert '"event": "progreso"' in capsys.readouterr().out

    plain = Ui()
    plain.console = None
    plain.print("texto")
    plain.info("info")
    plain.ok("ok")
    plain.warning("aviso")
    plain.error("error")
    plain.header("Cabecera")
    plain.table(["A", "B"], [["x", "largo"], ["yy", "z"]])
    plain.json({"x": 1})
    plain.event("ignored", None)
    plain.finalize_success(command="noop")
    plain.finalize_error(HomelabError("noop"), command="noop")
    captured = capsys.readouterr()
    assert "Cabecera" in captured.out and "largo" in captured.out
    assert "AVISO" in captured.err and "ERROR" in captured.err


def test_process_terminator_and_monitor_edge_paths(monkeypatch) -> None:
    request = ProcessRequest.from_args([Path("/bin/echo"), 1], timeout=0.1)
    assert request.command == ("/bin/echo", "1")

    process = FakeProcess(poll_values=[None], wait_errors=[subprocess.TimeoutExpired("x", 1)])
    monkeypatch.setattr("homelab.process_execution.os.killpg", lambda *_args: (_ for _ in ()).throw(ProcessLookupError()))
    ProcessTerminator.terminate(process, 0.01)  # group already gone and wait timeout

    calls: list[tuple[int, int]] = []
    outcomes = iter([None, None, ProcessLookupError()])
    def killpg(pid, sig):
        calls.append((pid, sig))
        outcome = next(outcomes)
        if isinstance(outcome, BaseException):
            raise outcome
    process = FakeProcess(poll_values=[None], wait_errors=[subprocess.TimeoutExpired("x", 1), None])
    monkeypatch.setattr("homelab.process_execution.os.killpg", killpg)
    ProcessTerminator.terminate(process, 0.01)
    assert len(calls) == 3

    terminated: list[bool] = []
    terminator = SimpleNamespace(terminate=lambda *_args: terminated.append(True))
    timeout_process = FakeProcess(communicate_error=subprocess.TimeoutExpired("cmd", 1))
    with pytest.raises(subprocess.TimeoutExpired):
        ProcessMonitor(terminator).communicate(timeout_process, request)
    assert terminated

    terminated.clear()
    interrupted = FakeProcess(communicate_error=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        ProcessMonitor(terminator).communicate(interrupted, request)
    assert terminated


def test_nas_watcher_guard_debounce_stop_and_resume(monkeypatch, tmp_path: Path) -> None:
    class State:
        def __init__(self):
            self.meta = {}
            self.updated = []
            self.previous = SimpleNamespace(stopped_apps=("a", "disabled", "missing"))
            self.apps = (
                SimpleNamespace(app_id="a", enabled=True, uses_nas=True, version="1", storage_paths={}),
                SimpleNamespace(app_id="disabled", enabled=False, uses_nas=True, version="1", storage_paths={}),
            )
        def nas_record(self): return self.previous
        def get_metadata(self, key, default=""): return self.meta.get(key, default)
        def set_metadata(self, key, value): self.meta[key] = value
        def installed_applications(self): return self.apps
        def update_nas(self, *args): self.updated.append(args)

    class Catalog:
        modules = {"a": object(), "disabled": object()}
        def topological_order(self, ids): return list(ids)

    class Docker:
        def __init__(self): self.calls=[]; self.fail_up=False
        def project_running(self, _path): return True
        def compose(self, path, args, **kwargs):
            self.calls.append((path, tuple(args), kwargs))
            if self.fail_up and args[0] == "up": raise OSError("up")

    state = State(); docker = Docker(); warnings=[]
    context = SimpleNamespace(paths=SimpleNamespace(locks_dir=tmp_path))
    status = SimpleNamespace(available=False, detail="down")
    storage = SimpleNamespace(nas_status=lambda: status)
    health = SimpleNamespace(wait=lambda *_args: None)
    logger = SimpleNamespace(warning=lambda *args: warnings.append(args))
    watcher = NasWatcher(context, {"storage": {"nas_mount": ""}, "local_root": str(tmp_path)}, Catalog(), state, docker, storage, health, logger)
    watcher.check()  # no NAS configured

    watcher.config["storage"]["nas_mount"] = "/nas"
    monkeypatch.setattr("homelab.operations.nas_watch.file_lock", lambda *_a, **_k: (_ for _ in ()).throw(LockError("busy")))
    watcher.check()

    from contextlib import nullcontext
    monkeypatch.setattr("homelab.operations.nas_watch.file_lock", lambda *_a, **_k: nullcontext())
    watcher.check()  # candidate change
    watcher.check()  # debounce reaches two, stops
    assert state.updated[-1][0] is False and docker.calls[-1][1] == ("stop",)

    status.available = True
    watcher.check()  # candidate change
    docker.fail_up = True
    watcher.check()  # resume, one fails, disabled/missing skipped
    assert state.updated[-1][0] is True and state.updated[-1][1] == ["a"] and warnings


def test_doctor_remaining_paths(monkeypatch, tmp_path: Path) -> None:
    doctor = Doctor.__new__(Doctor)
    doctor.findings = []
    doctor.config = {
        "local_root": str(tmp_path),
        "storage": {"nas_mount": "/nas", "backup_root": str(tmp_path / "missing")},
        "backup": {"backend": "filesystem"},
    }
    doctor.context = SimpleNamespace(paths=SimpleNamespace(credentials_file=tmp_path / "credentials"))
    doctor.lock_data = {}
    doctor.catalog = SimpleNamespace(
        modules={"a": object()},
        validate_dependencies=lambda: None,
        get=lambda _app: SimpleNamespace(backup=SimpleNamespace(supported=True)),
    )
    doctor.state = SimpleNamespace(
        db=SimpleNamespace(execute=lambda _sql: SimpleNamespace(fetchone=lambda: ("bad",))),
        installed_applications=lambda: (
            SimpleNamespace(app_id="skip", enabled=False, last_backup=None),
            SimpleNamespace(app_id="a", enabled=True, last_backup="invalid"),
        ),
    )
    route_calls = iter([
        SimpleNamespace(returncode=1, stdout="", stderr="no route"),
        SimpleNamespace(returncode=0, stdout="default", stderr=""),
        SimpleNamespace(returncode=0, stdout="dynamic", stderr=""),
    ])
    def doctor_run(args, **_kwargs):
        if args[0] == "systemctl":
            return SimpleNamespace(returncode=1, stdout="", stderr="disabled")
        return next(route_calls)
    doctor.runner = SimpleNamespace(run=doctor_run)
    doctor.storage = SimpleNamespace(
        nas_status=lambda: SimpleNamespace(available=True, mountpoint="/nas", filesystem="ext4", detail=""),
        validate_backup_root=lambda *_a, **_k: (_ for _ in ()).throw(ValueError("unsafe")),
    )
    doctor.docker = SimpleNamespace(
        info_ok=lambda: True,
        container_state_models=lambda _path: [SimpleNamespace(status="exited", health="", to_mapping=lambda: {"status":"exited"})],
    )

    monkeypatch.setattr("homelab.doctor.validate_config", lambda _cfg: None)
    monkeypatch.setattr("homelab.doctor.validate_lock", lambda _lock: None)
    monkeypatch.setattr("homelab.doctor.shutil.disk_usage", lambda _path: SimpleNamespace(free=1, total=100))
    monkeypatch.setattr(Path, "is_symlink", lambda self: False)
    code, findings = doctor.run(preflight=False)
    assert code == 1 and findings
    assert any(item.name == "Base de datos SQLite" and item.level == "error" for item in findings)
    assert any(item.name == "IP fija" and item.level == "warning" for item in findings)
    assert any(item.name == "Cifrado de backups" for item in findings)

    doctor.findings = []
    doctor.config["storage"] = {"nas_mount": "", "backup_root": ""}
    doctor.docker = SimpleNamespace(info_ok=lambda: False)
    doctor.runner = SimpleNamespace(run=lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    code, _ = doctor.run(preflight=True)
    assert code == 1
