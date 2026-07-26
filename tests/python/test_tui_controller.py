from __future__ import annotations

from types import SimpleNamespace

import pytest

from homelab.errors import CancelledError
from homelab.tui import TuiController


class UseCase:
    def __init__(self, result=None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[object] = []

    def execute(self, request=None, **kwargs):
        self.calls.append(request if request is not None else kwargs)
        if self.error:
            raise self.error
        return self.result


class Applications:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def set_selected(self, app_ids, *, selected):
        self.calls.append(("selected", app_ids, selected))
        return {"selected": app_ids}

    def set_feature(self, app_id, feature, *, enabled):
        self.calls.append(("feature", app_id, feature, enabled))
        return {"feature": feature}

    def set_version(self, app_id, version):
        self.calls.append(("version", app_id, version))
        return {"version": version}


class Lifecycle:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def backup_apps(self, app_id=None):
        self.calls.append(("backup", app_id))
        return {"backup": app_id}

    def restore(self, app_id, source, *, verify_only=False):
        self.calls.append(("restore", app_id, source, verify_only))


class ConfigurationSession:
    def __init__(self) -> None:
        self.settings = {"timezone": "Europe/Madrid"}
        self.calls: list[tuple[object, ...]] = []

    def current(self):
        return self.settings

    def validate(self):
        return True

    def set_path(self, path, value, *, dry_run=False):
        self.calls.append((path, value, dry_run))
        return {"changed": True}


class RuntimeCases:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def execute(self, action, *, keep=3):
        self.calls.append((action, keep))
        return {"action": action}


def application(*, status_error: Exception | None = None):
    apps = Applications()
    lifecycle = Lifecycle()
    config = ConfigurationSession()
    runtime = RuntimeCases()
    facade = SimpleNamespace(
        status=UseCase({"status": "ok"}, status_error),
        doctor=UseCase({"doctor": "ok"}),
        applications=apps,
        plan=UseCase(SimpleNamespace(plan="PLAN")),
        apply=UseCase({"applied": True}),
        operations=UseCase({"operation": True}),
        lifecycle=lifecycle,
        domains=UseCase({"domains": True}),
        runtime=runtime,
        configuration_session=config,
    )
    return facade, apps, lifecycle, config, runtime


def test_navigation_status_doctor_and_errors() -> None:
    facade, *_ = application()
    controller = TuiController(facade)
    controller.navigate("applications")
    assert controller.state.current_screen == "applications"
    assert controller.state.history == ["applications"]
    assert "Selección" in controller.state.message
    with pytest.raises(ValueError, match="Pantalla desconocida"):
        controller.navigate("missing")

    assert controller.load_status() == {"status": "ok"}
    assert controller.run_doctor(preflight=True) == {"doctor": "ok"}
    assert controller.state.busy is False
    assert controller.state.progress == ["estado", "diagnóstico"]

    broken, *_ = application(status_error=RuntimeError("fallo"))
    controller = TuiController(broken)
    with pytest.raises(RuntimeError, match="fallo"):
        controller.load_status()
    assert controller.state.busy is False
    assert "Error en estado" in controller.state.message


def test_applications_plan_apply_and_confirmation() -> None:
    facade, apps, *_ = application()
    controller = TuiController(facade)
    controller.set_applications(("immich",), selected=True)
    controller.set_feature("immich", "gpu", enabled=True)
    controller.set_version("immich", "1.2.3")
    assert apps.calls == [
        ("selected", ("immich",), True),
        ("feature", "immich", "gpu", True),
        ("version", "immich", "1.2.3"),
    ]

    result = controller.create_plan()
    assert result.plan == "PLAN"
    assert controller.apply_plan(result.plan, confirmed=True) == {"applied": True}
    with pytest.raises(CancelledError):
        controller.apply_plan(result.plan, confirmed=False)
    controller.cancel()
    assert controller.state.cancelled is True


def test_operations_backups_domains_runtime_and_configuration() -> None:
    facade, _apps, lifecycle, config, runtime = application()
    controller = TuiController(facade)

    controller.list_operations(limit=5)
    controller.resume("op-1")
    controller.rollback("op-1")
    with pytest.raises(CancelledError):
        controller.rollback("op-1", confirmed=False)

    controller.create_backup("immich")
    controller.verify_backup("immich", "/backup")
    controller.restore_backup("immich", "/backup")
    with pytest.raises(CancelledError):
        controller.restore_backup("immich", "/backup", confirmed=False)
    assert lifecycle.calls == [
        ("backup", "immich"),
        ("restore", "immich", "/backup", True),
        ("restore", "immich", "/backup", False),
    ]

    controller.apply_domains()
    with pytest.raises(CancelledError):
        controller.apply_domains(confirmed=False)
    controller.runtime_action("status")
    controller.runtime_action("prune", keep=4)
    with pytest.raises(CancelledError):
        controller.runtime_action("rollback", confirmed=False)
    assert runtime.calls == [("status", 3), ("prune", 4)]

    assert controller.current_configuration() == {"timezone": "Europe/Madrid"}
    assert controller.validate_configuration() is True
    controller.set_configuration(("timezone",), "UTC", dry_run=True)
    assert config.calls == [(('timezone',), "UTC", True)]


def test_busy_controller_rejects_concurrent_action() -> None:
    facade, *_ = application()
    controller = TuiController(facade)
    controller.state.busy = True
    with pytest.raises(RuntimeError, match="operación en curso"):
        controller.load_status()
