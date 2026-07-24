from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from homelab.context import AppContext
from homelab.runner import CommandRunner
from homelab.self_runtime import RuntimeManager
from homelab.services.credentials import CredentialExporter

ROOT = Path(__file__).resolve().parents[2]


def test_runtime_hash_ignores_virtualenv(tmp_path: Path, monkeypatch) -> None:
    copy = tmp_path / "root"
    import shutil
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".venv", "venv", "__pycache__", "dist"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / ".state"))
    context = AppContext.build(copy, dry_run=True)
    manager = RuntimeManager(context, CommandRunner(dry_run=True))
    first = manager.release_id()
    (copy / ".venv/bin").mkdir(parents=True)
    (copy / ".venv/bin/python").write_text("ignored", encoding="utf-8")
    assert manager.release_id() == first


class FakeCatalog:
    modules = {"immich": SimpleNamespace(order=1, name="Immich")}
    def get(self, app_id: str):
        return self.modules[app_id]


class FakeState:
    def applications(self):
        return {"immich": {"version": "3.0.3"}}


class FakeSecrets:
    def read(self, app_id: str):
        return {"IMMICH_ADMIN_PASSWORD": "visible", "DB_PASSWORD": "hidden", "DUCKDNS_TOKEN": "hidden"}


def test_credentials_exclude_internal_database_secrets(tmp_path: Path) -> None:
    target = tmp_path / "credenciales.txt"
    config = {
        "admin": {"user": "admin", "email": "admin@example.test"},
        "network": {"server_ip": "192.168.1.50"},
        "apps": {"immich": {"selected": True, "domain": "immich.example.test", "access": "lan"}},
    }
    exporter = CredentialExporter(target, "tester", config, FakeCatalog(), FakeState(), FakeSecrets())  # type: ignore[arg-type]
    text = exporter.render()
    assert "visible" in text
    assert "DB_PASSWORD" not in text and "DUCKDNS_TOKEN" not in text and "hidden" not in text
