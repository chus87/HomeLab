from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.context import AppContext
from homelab.models import (
    AccessDefinition,
    CredentialFieldDefinition,
    CredentialsDefinition,
    InstalledApplication,
)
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
    modules = {
        "immich": SimpleNamespace(
            order=1,
            name="Immich",
            access=AccessDefinition("http", None),
            credentials=CredentialsDefinition(
                "onboarding",
                "Completa el alta",
                (CredentialFieldDefinition("Contraseña propuesta", "secret", "IMMICH_ADMIN_PASSWORD"),),
            ),
        )
    }
    def get(self, app_id: str):
        return self.modules[app_id]


class FakeState:
    def installed_applications(self) -> tuple[InstalledApplication, ...]:
        return (
            InstalledApplication(
                "immich", "3.0.3", True, False, 2, "checksum", {}, (), "now", "now"
            ),
        )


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


def _installed(app_id: str, version: str = "1.0") -> InstalledApplication:
    return InstalledApplication(app_id, version, True, False, 2, "checksum", {}, (), "now", "now")


class MultiState:
    def installed_applications(self) -> tuple[InstalledApplication, ...]:
        return (
            _installed("unknown"),
            _installed("pihole", "2026.1"),
            _installed("home-assistant"),
            _installed("nginx-proxy-manager"),
            _installed("omnitools"),
        )


class MultiSecrets:
    def read(self, app_id: str) -> dict[str, str]:
        return {
            "pihole": {"PIHOLE_PASSWORD": "pi-secret"},
            "home-assistant": {},
            "nginx-proxy-manager": {"NPM_ADMIN_PASSWORD": "npm-secret"},
        }.get(app_id, {})


def test_credentials_render_all_field_sources_urls_order_and_unknown_apps(tmp_path: Path) -> None:
    from homelab.catalog import Catalog

    config = {
        "admin": {"user": "fallback-admin", "email": "admin@example.test"},
        "network": {"server_ip": "192.0.2.10"},
        "apps": {
            "pihole": {"domain": "pihole.example.test", "access": "lan"},
            "home-assistant": {"domain": "", "access": "none"},
            "nginx-proxy-manager": {"domain": "", "access": "none"},
            "omnitools": {"domain": "", "access": "none"},
        },
    }
    exporter = CredentialExporter(
        tmp_path / "credenciales.txt",
        "tester",
        config,
        Catalog(ROOT / "apps").load(),
        MultiState(),
        MultiSecrets(),
    )  # type: ignore[arg-type]

    text = exporter.render()

    assert "URL: https://pihole.example.test" in text
    assert "URL: http://192.0.2.10:8123" in text
    assert "URL: http://192.0.2.10:81" in text
    assert "Configura un dominio o consulta el README" in text
    assert "Contraseña: pi-secret" in text
    assert "Usuario: admin" in text
    assert "Usuario propuesto: fallback-admin" in text
    assert "Usuario/correo: admin@example.test" in text
    assert "npm-secret" in text
    assert "unknown" not in text
    assert text.index("Nginx Proxy Manager") < text.index("Pi-hole") < text.index("Home Assistant") < text.index("OmniTools")
    assert "contraseñas internas de bases de datos" in text


def test_field_value_defaults_and_empty_credentials_declaration(tmp_path: Path) -> None:
    field_secret = CredentialFieldDefinition("Secret", "secret", "MISSING", "default", "admin.missing")
    field_config = CredentialFieldDefinition("Config", "config", "admin.missing", "fallback")
    field_literal = CredentialFieldDefinition("Literal", "literal", "literal-value")
    module = SimpleNamespace(
        order=1,
        name="Vacía",
        access=AccessDefinition("http", None),
        credentials=CredentialsDefinition("none", "", ()),
    )
    catalog = SimpleNamespace(modules={"empty": module}, get=lambda _app_id: module)
    state = SimpleNamespace(installed_applications=lambda: (_installed("empty"),))
    secrets = SimpleNamespace(read=lambda _app_id: {})
    config = {"admin": {}, "network": {"server_ip": ""}, "apps": {"empty": {}}}
    exporter = CredentialExporter(tmp_path / "credentials", "tester", config, catalog, state, secrets)  # type: ignore[arg-type]

    assert exporter._field_value(field_secret, {}) == "default"
    assert exporter._field_value(field_config, {}) == "fallback"
    assert exporter._field_value(field_literal, {}) == "literal-value"
    assert "Esta aplicación no genera credenciales propias." in exporter.render()


def test_write_directly_sets_private_mode_and_owner(tmp_path: Path, monkeypatch) -> None:
    from homelab.catalog import Catalog
    from homelab.config import default_config

    target = tmp_path / "credentials.txt"
    config = default_config("tester", tmp_path)
    account = SimpleNamespace(pw_uid=123, pw_gid=456)
    monkeypatch.setattr("homelab.services.credentials.pwd.getpwnam", lambda _user: account)
    monkeypatch.setattr("homelab.services.credentials.grp.getgrgid", lambda _gid: SimpleNamespace(gr_name="group"))
    monkeypatch.setattr("homelab.services.credentials.os.access", lambda _path, _mode: True)
    ownership: list[tuple[Path, int, int]] = []
    monkeypatch.setattr("homelab.services.credentials.os.chown", lambda path, uid, gid: ownership.append((path, uid, gid)))
    exporter = CredentialExporter(
        target,
        "tester",
        config,
        Catalog(ROOT / "apps").load(),
        SimpleNamespace(installed_applications=lambda: ()),
        SimpleNamespace(read=lambda _app_id: {}),
    )  # type: ignore[arg-type]

    exporter.write()

    assert target.is_file()
    assert oct(target.stat().st_mode & 0o777) == "0o600"
    assert ownership == [(target, 123, 456)]


def test_write_uses_sudo_install_and_always_removes_temporary_file(tmp_path: Path, monkeypatch) -> None:
    from homelab.catalog import Catalog
    from homelab.config import default_config

    target = tmp_path / "locked" / "credentials.txt"
    config = default_config("tester", tmp_path)
    account = SimpleNamespace(pw_uid=123, pw_gid=456)
    monkeypatch.setattr("homelab.services.credentials.pwd.getpwnam", lambda _user: account)
    monkeypatch.setattr("homelab.services.credentials.grp.getgrgid", lambda _gid: SimpleNamespace(gr_name="group"))
    monkeypatch.setattr("homelab.services.credentials.os.access", lambda _path, _mode: False)
    monkeypatch.setattr("homelab.services.credentials.tempfile.gettempdir", lambda: str(tmp_path))
    calls: list[list[str]] = []

    def fake_run(args: list[str], *, check: bool) -> None:
        assert check is True
        calls.append(args)
        assert Path(args[-2]).is_file()
        raise subprocess.CalledProcessError(1, args)

    import subprocess
    monkeypatch.setattr("homelab.services.credentials.subprocess.run", fake_run)
    exporter = CredentialExporter(
        target,
        "tester",
        config,
        Catalog(ROOT / "apps").load(),
        SimpleNamespace(installed_applications=lambda: ()),
        SimpleNamespace(read=lambda _app_id: {}),
    )  # type: ignore[arg-type]

    with pytest.raises(subprocess.CalledProcessError):
        exporter.write()

    assert calls[0][:8] == ["sudo", "install", "-m", "0600", "-o", "tester", "-g", "group"]
    assert not list(tmp_path.glob(".credenciales.*"))
