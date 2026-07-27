from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

import pytest

from homelab.errors import MissingDependencyError
from homelab.tui.app import run_tui


def test_tui_reports_missing_optional_dependency(monkeypatch) -> None:
    for name in tuple(sys.modules):
        if name == "textual" or name.startswith("textual."):
            monkeypatch.delitem(sys.modules, name, raising=False)
    with pytest.raises(MissingDependencyError, match="opcional"):
        run_tui(SimpleNamespace(application=None))


class ContextWidget:
    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.id = kwargs.get("id")
        self.value = args[0] if args else ""

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def update(self, value) -> None:
        self.value = value


class ListView(ContextWidget):
    class Selected:
        def __init__(self, item) -> None:
            self.item = item


class ListItem(ContextWidget):
    pass


class Static(ContextWidget):
    pass


class FakeApp:
    last_instance = None

    def __init_subclass__(cls, **kwargs) -> None:
        return super().__init_subclass__()

    @classmethod
    def __class_getitem__(cls, _item):
        return cls

    def __init__(self) -> None:
        FakeApp.last_instance = self
        self.summary = Static("", id="summary")
        self.title = ""
        self.sub_title = ""

    def query_one(self, _selector, _widget_type):
        return self.summary

    def run(self) -> None:
        list(self.compose())
        self.on_mount()
        self.on_list_view_selected(ListView.Selected(SimpleNamespace(id="nav-applications")))
        self.on_list_view_selected(ListView.Selected(SimpleNamespace(id=None)))
        self.action_refresh_status()


def install_fake_textual(monkeypatch) -> None:
    textual = ModuleType("textual")
    app = ModuleType("textual.app")
    containers = ModuleType("textual.containers")
    widgets = ModuleType("textual.widgets")
    app.App = FakeApp
    app.ComposeResult = object
    containers.Horizontal = ContextWidget
    containers.VerticalScroll = ContextWidget
    widgets.Footer = ContextWidget
    widgets.Header = ContextWidget
    widgets.Label = ContextWidget
    widgets.ListItem = ListItem
    widgets.ListView = ListView
    widgets.Static = Static
    monkeypatch.setitem(sys.modules, "textual", textual)
    monkeypatch.setitem(sys.modules, "textual.app", app)
    monkeypatch.setitem(sys.modules, "textual.containers", containers)
    monkeypatch.setitem(sys.modules, "textual.widgets", widgets)


class StatusUseCase:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def execute(self):
        if self.error:
            raise self.error
        return SimpleNamespace(
            configuration_valid=True,
            docker_available=True,
            nas_available=False,
            applications=(1, 2),
            overdue_backups=("immich",),
            interrupted_operations=(),
        )


def test_tui_shell_runs_with_textual_adapter(monkeypatch) -> None:
    install_fake_textual(monkeypatch)
    runtime = SimpleNamespace(application=SimpleNamespace(status=StatusUseCase()))
    assert run_tui(runtime) == 0
    instance = FakeApp.last_instance
    assert instance.title == "NidoOps"
    assert "Aplicaciones instaladas: 2" in instance.summary.value


def test_tui_shell_keeps_event_loop_alive_on_status_error(monkeypatch) -> None:
    install_fake_textual(monkeypatch)
    runtime = SimpleNamespace(application=SimpleNamespace(status=StatusUseCase(RuntimeError("sin Docker"))))
    assert run_tui(runtime) == 0
    assert "Error al cargar el estado: sin Docker" in FakeApp.last_instance.summary.value
