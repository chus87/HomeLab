from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.catalog import Catalog
from homelab.doctor import Doctor
from homelab.models import InstalledApplication
from homelab.models.docker import DockerContainerState
from homelab.runner import CommandResult
from homelab.storage import NasStatus

ROOT = Path(__file__).resolve().parents[2]


def _installed(
    app_id: str = "pihole",
    *,
    enabled: bool = True,
    last_backup: str | None = None,
) -> InstalledApplication:
    return InstalledApplication(
        app_id=app_id,
        version="1.0",
        enabled=enabled,
        uses_nas=False,
        module_schema=1,
        module_checksum="abc",
        storage_paths={},
        image_lock=(),
        installed_at=None,
        updated_at=None,
        last_backup=last_backup,
    )


class FakeState:
    def __init__(self, installed: list[InstalledApplication] | None = None, quick: str = "ok") -> None:
        self._installed = installed or []
        self.db = SimpleNamespace(
            execute=lambda _statement: SimpleNamespace(fetchone=lambda: (quick,))
        )

    def installed_applications(self) -> list[InstalledApplication]:
        return list(self._installed)


class FakeRunner:
    def __init__(self, results: list[CommandResult] | None = None) -> None:
        self.results = list(results or [])
        self.calls: list[tuple[str, ...]] = []

    def run(self, args: list[str], **_kwargs: object) -> CommandResult:
        self.calls.append(tuple(args))
        if self.results:
            return self.results.pop(0)
        return CommandResult(tuple(args), 0, "", "", 0.0)


class FakeDocker:
    def __init__(self, *, available: bool = True, states: list[DockerContainerState] | None = None) -> None:
        self.available = available
        self.states = states or []

    def info_ok(self) -> bool:
        return self.available

    def container_state_models(self, _app_dir: Path) -> list[DockerContainerState]:
        return list(self.states)


class FakeStorage:
    def __init__(self, *, available: bool = True, invalid_backup: bool = False) -> None:
        self.available = available
        self.invalid_backup = invalid_backup

    def nas_status(self) -> NasStatus:
        return NasStatus(self.available, "/mnt/nas", "ext4", "ok" if self.available else "desmontado")

    def validate_backup_root(self, _path: Path, *, require_write: bool) -> None:
        assert require_write is False
        if self.invalid_backup:
            raise ValueError("destino inválido")


def _doctor(
    tmp_path: Path,
    *,
    state: FakeState | None = None,
    runner: FakeRunner | None = None,
    docker: FakeDocker | None = None,
    storage: FakeStorage | None = None,
    nas_mount: str = "",
    backup_root: str = "",
    backup_backend: str = "restic",
) -> Doctor:
    credentials = tmp_path / "credentials.txt"
    context = SimpleNamespace(paths=SimpleNamespace(credentials_file=credentials))
    config = {
        "schema_version": 4,
        "local_root": str(tmp_path / "apps"),
        "admin": {"user": "tester", "group": "tester"},
        "storage": {
            "mode": "local",
            "active_backend": "local",
            "pinned": False,
            "nas_mount": nas_mount,
            "backup_root": backup_root,
        },
        "backup": {
            "backend": backup_backend,
            "verify_after_backup": True,
        },
        "network": {},
        "duckdns": {"enabled": False},
        "schedules": {
            "backup_days": "*-*-*",
            "backup_time": "03:00:00",
            "system_update_day": "Sun",
            "system_update_time": "04:00:00",
            "retention": 7,
        },
        "apps": {},
    }
    lock_data = {"schema_version": 4, "generated_at": None, "installer_version": None, "apps": {}}
    return Doctor(
        context,
        config,
        lock_data,
        Catalog(ROOT / "apps").load(),
        state or FakeState(),
        runner or FakeRunner(),
        docker or FakeDocker(),
        storage or FakeStorage(),
    )


def _result(args: tuple[str, ...], code: int, stdout: str = "", stderr: str = "") -> CommandResult:
    return CommandResult(args, code, stdout, stderr, 0.0)


def test_check_records_success_warning_and_error(tmp_path: Path) -> None:
    doctor = _doctor(tmp_path)

    assert doctor.check("bien", lambda: "detalle") == "detalle"
    assert doctor.check("sin detalle", lambda: True) is True
    assert doctor.check("aviso", lambda: (_ for _ in ()).throw(ValueError("fallo")), warning=True) is None
    assert doctor.check("error", lambda: (_ for _ in ()).throw(RuntimeError("roto"))) is None

    assert [(item.level, item.name, item.detail) for item in doctor.findings] == [
        ("ok", "bien", "detalle"),
        ("ok", "sin detalle", ""),
        ("warning", "aviso", "fallo"),
        ("error", "error", "roto"),
    ]


def test_network_checks_route_and_dynamic_address(tmp_path: Path) -> None:
    runner = FakeRunner(
        [
            _result(("ip",), 1, stderr="sin ruta"),
            _result(("ip",), 0, stdout="default via 192.0.2.1"),
            _result(("ip",), 0, stdout="2: eth0 inet 192.0.2.2/24 dynamic scope global"),
        ]
    )
    doctor = _doctor(tmp_path, runner=runner)

    doctor._check_network()

    assert [(item.level, item.name) for item in doctor.findings] == [
        ("error", "Ruta IPv4"),
        ("warning", "IP fija"),
    ]


def test_network_without_default_route_stops_address_probe(tmp_path: Path) -> None:
    runner = FakeRunner(
        [
            _result(("ip",), 0, stdout="1.1.1.1 via 192.0.2.1"),
            _result(("ip",), 0, stdout=""),
        ]
    )
    doctor = _doctor(tmp_path, runner=runner)

    doctor._check_network()

    assert [item.name for item in doctor.findings] == ["Ruta IPv4"]
    assert len(runner.calls) == 2


def test_storage_reports_unavailable_nas_and_invalid_backup(tmp_path: Path) -> None:
    doctor = _doctor(
        tmp_path,
        storage=FakeStorage(available=False, invalid_backup=True),
        nas_mount="/mnt/nas",
        backup_root=str(tmp_path / "backups"),
    )

    doctor._check_storage()

    by_name = {item.name: item for item in doctor.findings}
    assert by_name["NAS"].level == "error"
    assert by_name["Destino de backups"].detail == "destino inválido"
    assert "Espacio local" in by_name
    assert "Espacio de backups" not in by_name


def test_space_distinguishes_missing_low_and_healthy_capacity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doctor = _doctor(tmp_path)
    missing = tmp_path / "missing"
    doctor._space("ausente", missing, create=False)
    monkeypatch.setattr("homelab.doctor.shutil.disk_usage", lambda _path: SimpleNamespace(total=100, free=5))
    doctor._space("bajo", tmp_path)
    monkeypatch.setattr("homelab.doctor.shutil.disk_usage", lambda _path: SimpleNamespace(total=100, free=50))
    doctor._space("bien", tmp_path)

    assert [(item.level, item.name) for item in doctor.findings] == [
        ("error", "ausente"),
        ("warning", "bajo"),
        ("ok", "bien"),
    ]


def test_docker_reports_unavailable_healthy_and_unhealthy_apps(tmp_path: Path) -> None:
    unavailable = _doctor(tmp_path, docker=FakeDocker(available=False))
    unavailable._check_docker()
    assert unavailable.findings[0].level == "warning"

    healthy_state = DockerContainerState("id1", "pihole", "running", "healthy")
    healthy = _doctor(
        tmp_path,
        state=FakeState([_installed()]),
        docker=FakeDocker(states=[healthy_state]),
    )
    healthy._check_docker()
    assert [item.level for item in healthy.findings] == ["ok", "ok"]

    broken_state = DockerContainerState("id2", "pihole", "exited", "unhealthy")
    broken = _doctor(
        tmp_path,
        state=FakeState([_installed()]),
        docker=FakeDocker(states=[broken_state]),
    )
    broken._check_docker()
    assert broken.findings[-1].level == "error"
    assert '"status": "exited"' in broken.findings[-1].detail


def test_backup_freshness_handles_missing_invalid_old_fresh_and_unknown(tmp_path: Path) -> None:
    now = datetime.now().astimezone()
    state = FakeState(
        [
            _installed("unknown", last_backup=None),
            _installed("pihole", last_backup=None),
            _installed("immich", last_backup="no-es-fecha"),
            _installed("nextcloud", last_backup=(now - timedelta(days=6)).isoformat()),
            _installed("lubelogger", last_backup=now.isoformat()),
        ]
    )
    doctor = _doctor(tmp_path, state=state)

    doctor._backup_freshness()

    assert [(item.level, item.name) for item in doctor.findings] == [
        ("warning", "Backup pihole"),
        ("warning", "Backup immich"),
        ("warning", "Backup nextcloud"),
        ("ok", "Backup lubelogger"),
    ]


def test_timers_report_each_unit_independently(tmp_path: Path) -> None:
    runner = FakeRunner([_result(("systemctl",), 0), _result(("systemctl",), 1)])
    doctor = _doctor(tmp_path, runner=runner)

    doctor._timers()

    assert [(item.level, item.name) for item in doctor.findings] == [
        ("ok", "homelab-backup.timer"),
        ("warning", "homelab-system-update.timer"),
    ]


def test_run_returns_error_warning_or_success_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for level, expected in (("error", 1), ("warning", 2), ("ok", 0)):
        doctor = _doctor(tmp_path)
        monkeypatch.setattr(doctor, "_check_core", lambda d=doctor, l=level: getattr(d, l)("resultado", "x"))
        monkeypatch.setattr(doctor, "_check_network", lambda: None)
        monkeypatch.setattr(doctor, "_check_storage", lambda: None)
        monkeypatch.setattr(doctor, "_check_docker", lambda: None)
        monkeypatch.setattr(doctor, "_check_operational_state", lambda: pytest.fail("preflight no debe llamarlo"))
        code, findings = doctor.run(preflight=True)
        assert code == expected
        assert findings[0].level == level
