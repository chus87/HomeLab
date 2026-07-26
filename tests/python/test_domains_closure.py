from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.config import default_config
from homelab.errors import CommandError, ConflictError, RollbackError, ValidationError
from homelab.integrations import DnsRecord, NpmCertificate, NpmDnsProvider, ProxyHostRequest
from homelab.models import InstalledApplication
from homelab.operations.domains.desired_state import build_desired_records
from homelab.operations.domains.documentation import docs_snapshot, restore_docs, write_domain_docs
from homelab.operations.domains.manager import DomainManager
from homelab.operations.domains.models import ProxyMutation, validate_domain
from homelab.operations.domains.proxy_host_reconciler import index_proxy_hosts
from homelab.prompts import ScriptedPrompt
from homelab.runner import CommandResult


def installed(app_id: str) -> InstalledApplication:
    return InstalledApplication(app_id, "1.0", True, False, 1, "sum", {"data": "/data"}, (), None, None)


class DomainState:
    def __init__(self) -> None:
        self.installed = {"nginx-proxy-manager": installed("nginx-proxy-manager")}
        self.dns: dict[str, dict] = {}
        self.proxy: dict[str, dict] = {}
        self.calls: list[tuple[str, object]] = []
        self.fail_restore_dns = False
        self.fail_restore_proxy = False

    def installed_application(self, app_id):
        return self.installed.get(app_id)

    def begin_operation(self, command):
        self.calls.append(("begin", command)); return "op"

    def step(self, *args): self.calls.append(("step", args))
    def finish_operation(self, *args, **kwargs): self.calls.append(("finish", (args, kwargs)))
    def managed_dns_records(self):
        return tuple(SimpleNamespace(domain=k, to_mapping=lambda v=v: dict(v)) for k, v in self.dns.items())
    def managed_proxy_host_records(self):
        return tuple(SimpleNamespace(app_id=k, to_mapping=lambda v=v: dict(v)) for k, v in self.proxy.items())
    def restore_managed_dns(self, value):
        if self.fail_restore_dns: raise RuntimeError("dns rollback")
        self.dns = {k: dict(v) for k, v in value.items()}; self.calls.append(("restore-dns", value))
    def restore_managed_proxy_hosts(self, value):
        if self.fail_restore_proxy: raise RuntimeError("proxy rollback")
        self.proxy = {k: dict(v) for k, v in value.items()}; self.calls.append(("restore-proxy", value))
    def remove_managed_dns(self, domain): self.dns.pop(domain, None); self.calls.append(("remove-dns", domain))
    def set_managed_dns(self, domain, app_id, address): self.dns[domain] = {"domain": domain, "app_id": app_id, "address": address}
    def set_managed_proxy(self, app_id, domain, remote_id, certificate_id):
        self.proxy[app_id] = {"app_id": app_id, "domain": domain, "remote_id": remote_id, "certificate_id": certificate_id}
    def remove_managed_proxy(self, app_id): self.proxy.pop(app_id, None); self.calls.append(("remove-proxy", app_id))


class Catalog:
    def __init__(self, tmp_path: Path) -> None:
        module_dir = tmp_path / "module"
        module_dir.mkdir(exist_ok=True)
        self.demo = SimpleNamespace(
            name="Demo",
            capabilities=SimpleNamespace(dns=True),
            proxy=SimpleNamespace(enabled=True, host="demo", port=8080, scheme="http", websocket=True),
            module_dir=module_dir,
        )
        self.npm = SimpleNamespace(
            name="NPM", capabilities=SimpleNamespace(dns=False),
            proxy=SimpleNamespace(enabled=True, host="npm", port=81, scheme="http", websocket=False),
            module_dir=module_dir,
        )
        self.modules = {"demo": self.demo, "nginx-proxy-manager": self.npm}
    def get(self, app_id): return self.modules[app_id]


class Npm:
    def __init__(self) -> None:
        self.hosts: list[dict] = []
        self.closed = False
        self.deleted: list[int] = []
        self.created_certificate = 71
        self.certificates_value: list[NpmCertificate] = []
        self.providers_value: list[NpmDnsProvider] = [NpmDnsProvider("duckdns", "DuckDNS")]
        self.calls: list[tuple[str, object]] = []
    def authenticate(self, email, password): self.calls.append(("auth", (email, password)))
    def check_schema(self): self.calls.append(("schema", None))
    def close(self): self.closed = True
    def list_proxy_hosts(self): return [dict(item) for item in self.hosts]
    def delete_proxy_host(self, remote_id): self.deleted.append(remote_id); self.hosts = [h for h in self.hosts if h.get("id") != remote_id]
    def restore_proxy_host(self, remote_id, previous): return {**previous, "id": remote_id}
    def recreate_proxy_host(self, previous): return {**previous, "id": int(previous.get("id", 99)) or 99}
    def update_proxy_host(self, remote_id, request): return {"id": remote_id}
    def create_proxy_host(self, request): return {"id": 42}
    def certificates(self): return self.certificates_value
    def providers(self): return self.providers_value
    def create_certificate(self, base, email, token): self.calls.append(("cert", (base, email, token))); return self.created_certificate
    def delete_certificate(self, cert): self.calls.append(("delete-cert", cert))


class PiHole:
    def __init__(self) -> None:
        self.records = ["old"]
        self.reconciled = None
    def list_local_records(self): return list(self.records)
    def reconcile(self, desired, previous): self.reconciled = (desired, previous)
    def replace_local_records(self, records): self.records = list(records)


def manager(tmp_path: Path) -> tuple[DomainManager, DomainState, Catalog]:
    value = object.__new__(DomainManager)
    value.context = SimpleNamespace(assume_yes=False, paths=SimpleNamespace(state_dir=tmp_path / "state"))
    value.context.paths.state_dir.mkdir()
    value.config = default_config("tester", tmp_path)
    value.config["local_root"] = str(tmp_path / "apps")
    Path(value.config["local_root"]).mkdir()
    value.config["network"].update({"server_ip": "192.168.1.10", "lan_subnet": "192.168.1.10/24"})
    value.config["admin"]["email"] = "admin@example.test"
    value.config["apps"] = {
        "demo": {"selected": True, "domain": "demo.example.test", "access": "lan"},
        "nginx-proxy-manager": {"selected": True, "domain": "npm.example.test", "access": "lan"},
    }
    value.catalog = Catalog(tmp_path)
    value.state = DomainState()
    value.docker = SimpleNamespace()
    value.secrets = SimpleNamespace(get=lambda *args: "password")
    value.hooks = SimpleNamespace(run=lambda *args, **kwargs: value.state.calls.append(("hook", (args, kwargs))))
    value.backup = SimpleNamespace(
        create=lambda *args, **kwargs: {"backup_id": "backup-1"},
        runner=SimpleNamespace(run=lambda *args, **kwargs: CommandResult(("cmd",), 0, "token\n", "", 0)),
    )
    value.logger = None
    value.prompt = ScriptedPrompt([])
    value.pihole_factory = lambda: PiHole()
    value.npm_factory = lambda: Npm()
    value.config_store = SimpleNamespace()
    return value, value.state, value.catalog


def test_domain_models_desired_state_and_proxy_index(tmp_path: Path) -> None:
    assert validate_domain(" Demo.Example.Test ") == "demo.example.test"
    for invalid in ("bad", "a/b.test", "a b.test", "a:" + "x" * 260):
        with pytest.raises(ValidationError): validate_domain(invalid)

    config = default_config("u", tmp_path)
    catalog = Catalog(tmp_path)
    with pytest.raises(ValidationError, match="IP"):
        build_desired_records(config, catalog)
    config["network"]["server_ip"] = "192.0.2.1"
    config["apps"] = {
        "off": {"selected": False, "domain": "off.example.test", "access": "lan"},
        "none": {"selected": True, "domain": "none.example.test", "access": "none"},
        "missing": {"selected": True, "domain": "", "access": "lan"},
        "unknown": {"selected": True, "domain": "unknown.example.test", "access": "lan"},
        "demo": {"selected": True, "domain": "DEMO.EXAMPLE.TEST", "access": "lan"},
    }
    records = build_desired_records(config, catalog)
    assert records == [DnsRecord("192.0.2.1", "demo.example.test", "demo")]
    catalog.modules["other"] = catalog.demo
    config["apps"]["other"] = {"selected": True, "domain": "demo.example.test", "access": "lan"}
    with pytest.raises(ConflictError, match="asignado"):
        build_desired_records(config, catalog)

    by_domain, by_id = index_proxy_hosts([
        {"id": 4, "domain_names": ["A.TEST", "b.test"]},
        {"id": 0, "domain_names": "invalid"},
        {"domain_names": ["c.test"]},
    ])
    assert by_domain["a.test"]["id"] == 4 and 4 in by_id and "c.test" in by_domain


def test_domain_documentation_snapshot_restore_and_write(tmp_path: Path) -> None:
    config = default_config("u", tmp_path)
    config["local_root"] = str(tmp_path / "apps")
    config["network"]["server_ip"] = "192.0.2.1"
    catalog = Catalog(tmp_path)
    config["apps"] = {
        "unknown": {"selected": True},
        "demo": {"selected": True, "domain": "demo.example.test", "access": "lan"},
        "nginx-proxy-manager": {"selected": False},
    }
    root = Path(config["local_root"]); root.mkdir()
    report = root / "CONFIGURACION-DOMINIOS.md"; report.write_text("old")
    snapshot = docs_snapshot(config, catalog)
    write_domain_docs(config, catalog)
    assert "Demo" in report.read_text() and (root / "demo" / "PROXY-HOSTS.md").is_file()
    restore_docs(snapshot)
    assert report.read_text() == "old" and not (root / "demo" / "PROXY-HOSTS.md").exists()

    link = root / "demo" / "PROXY-HOSTS.md"; link.parent.mkdir(exist_ok=True); link.symlink_to(tmp_path / "outside")
    with pytest.raises(ConflictError, match="enlazado"): docs_snapshot(config, catalog)
    with pytest.raises(ConflictError, match="enlace simbólico"): restore_docs({link: b"x"})


def test_rollback_proxy_journal_all_mutations(tmp_path: Path) -> None:
    mgr, state, _ = manager(tmp_path)
    npm = Npm(); npm.hosts = [{"id": 1, "domain_names": ["created.test"]}, {"id": 2, "domain_names": ["old.test"]}]
    snapshot = {"update": {"remote_id": 2}, "delete": {"remote_id": 3}}
    journal = [
        ProxyMutation("update", "update", 2, {"id": 2, "domain_names": ["old.test"]}),
        ProxyMutation("delete", "delete", 3, {"id": 3, "domain_names": ["deleted.test"]}),
        ProxyMutation("create", "create", 1),
    ]
    mgr._rollback_proxy_journal(npm, journal, snapshot)
    assert 1 in npm.deleted and state.proxy["update"]["remote_id"] == 2

    with pytest.raises(RollbackError, match="estado anterior"):
        mgr._rollback_proxy_journal(npm, [ProxyMutation("update", "x", 8, None)], {})
    with pytest.raises(RollbackError, match="desconocida"):
        mgr._rollback_proxy_journal(npm, [ProxyMutation("weird", "x", 8, {"id": 8})], {})
    npm.recreate_proxy_host = lambda previous: {"id": 0}
    with pytest.raises(RollbackError, match="no confirmó"):
        mgr._rollback_proxy_journal(npm, [ProxyMutation("delete", "x", 8, {"id": 8})], {})


def test_restore_hooks_and_pihole_reconciliation(tmp_path: Path) -> None:
    mgr, state, catalog = manager(tmp_path)
    state.installed["demo"] = installed("demo")
    mgr._restore_post_domain_hooks({
        "demo": {"domain": "old.example.test"},
        "missing": {"domain": "x.example.test"},
    })
    assert any(name == "hook" for name, _ in state.calls)
    del state.installed["demo"]
    mgr._restore_post_domain_hooks({"demo": {"domain": "old.example.test"}})

    state.dns = {"old.example.test": {"domain": "old.example.test", "app_id": "old", "address": "192.0.2.1"}}
    client = PiHole()
    mgr._apply_pihole(client)
    assert "old.example.test" not in state.dns and "demo.example.test" in state.dns
    mgr.pihole_factory = lambda: client
    mgr._apply_pihole()


def test_duckdns_token_certificate_and_lan(tmp_path: Path, monkeypatch) -> None:
    mgr, _, _ = manager(tmp_path)
    with pytest.raises(ValidationError, match="Token"):
        mgr.install_duckdns_token("bad token")
    mgr.install_duckdns_token("valid_TOKEN-1")
    assert not list(mgr.context.paths.state_dir.glob("duckdns-token-*"))

    mgr.backup.runner.run = lambda *args, **kwargs: CommandResult(("cmd",), 1, "ignored", "", 0)
    assert mgr._read_root_token() == ""
    mgr.backup.runner.run = lambda *args, **kwargs: CommandResult(("cmd",), 0, " abc \n", "", 0)
    assert mgr._read_root_token() == "abc"

    npm = Npm()
    mgr.config["duckdns"] = {"enabled": False, "base_domain": ""}
    assert mgr._certificate(npm) == (0, 0)
    mgr.config["duckdns"] = {"enabled": True, "base_domain": "example.test"}
    with pytest.raises(ValidationError, match="DuckDNS"): mgr._certificate(npm)

    updates: list[str] = []
    monkeypatch.setattr(
        "homelab.operations.domains.manager.DuckDnsClient",
        lambda *args, **kwargs: SimpleNamespace(update=lambda base: updates.append(base)),
    )
    mgr.config["duckdns"]["base_domain"] = "home.duckdns.org"
    mgr._read_root_token = lambda: "token"
    npm.certificates_value = [NpmCertificate(9, ("*.home.duckdns.org",), "letsencrypt")]
    assert mgr._certificate(npm) == (9, 0)
    npm.certificates_value = []
    npm.providers_value = []
    with pytest.raises(CommandError, match="proveedor DuckDNS"): mgr._certificate(npm)
    npm.providers_value = [NpmDnsProvider("", "duckdns")]
    assert mgr._certificate(npm) == (71, 71)
    assert updates

    installed_tokens: list[str] = []
    mgr._read_root_token = lambda: ""
    mgr.prompt = ScriptedPrompt(["prompt-token"])
    mgr.install_duckdns_token = lambda token: installed_tokens.append(token)
    assert mgr._certificate(npm) == (71, 71)
    assert installed_tokens == ["prompt-token"]

    mgr.config["network"]["lan_subnet"] = ""
    with pytest.raises(ValidationError, match="detectado"): mgr._lan_subnet()
    mgr.config["network"]["lan_subnet"] = "bad"
    with pytest.raises(ValidationError, match="no válida"): mgr._lan_subnet()
    mgr.config["network"]["lan_subnet"] = "192.168.2.8/24"
    assert mgr._lan_subnet() == "192.168.2.0/24"


def test_assigned_proxy_requests_and_reconcile(tmp_path: Path) -> None:
    mgr, state, catalog = manager(tmp_path)
    mgr.config["apps"].update({
        "unknown": {"selected": True, "domain": "u.example.test", "access": "lan"},
        "off": {"selected": False, "domain": "o.example.test", "access": "lan"},
    })
    assert mgr._assigned_proxy_domains() == {"demo.example.test": "demo"}
    catalog.modules["other"] = catalog.demo
    mgr.config["apps"]["other"] = {"selected": True, "domain": "demo.example.test", "access": "lan"}
    with pytest.raises(ConflictError, match="asignado"): mgr._assigned_proxy_domains()
    del mgr.config["apps"]["other"]

    advanced = catalog.demo.module_dir / "nginx-advanced.conf"; advanced.write_text("proxy_buffering off;\n")
    request = mgr._proxy_request("demo", mgr.config["apps"]["demo"], 12, "example.test")
    assert request.certificate_id == 12 and "allow 192.168.1.0/24" in request.advanced
    mgr.config["apps"]["demo"]["access"] = "public"
    assert mgr._proxy_request("demo", mgr.config["apps"]["demo"], 12, "other.test").certificate_id == 0

    npm = Npm(); journal: list[ProxyMutation] = []
    req = ProxyHostRequest("demo.example.test", "demo", 8080, "http", True, "public", "", 0)
    existing = {req.domain: {"id": 4}}
    with pytest.raises(ConflictError, match="no fue creado"): mgr._reconcile_proxy_host(npm, "demo", req, existing, {4: existing[req.domain]}, {}, journal)
    with pytest.raises(ConflictError, match="manual"): mgr._reconcile_proxy_host(npm, "demo", req, existing, {4: existing[req.domain]}, {"demo": {"remote_id": 5}}, journal)
    with pytest.raises(ConflictError, match="ya no existe"): mgr._reconcile_proxy_host(npm, "demo", req, {}, {}, {"demo": {"remote_id": 5}}, journal)
    assert mgr._reconcile_proxy_host(npm, "demo", req, {}, {5: {"id": 5}}, {"demo": {"remote_id": 5}}, journal) == 5
    assert journal[-1].action == "update"
    assert mgr._reconcile_proxy_host(npm, "new", req, {}, {}, {}, journal) == 42
    npm.create_proxy_host = lambda request: {"id": 0}
    with pytest.raises(CommandError, match="no ha confirmado"): mgr._reconcile_proxy_host(npm, "new", req, {}, {}, {}, journal)

    state.installed["demo"] = installed("demo")
    mgr._run_post_domain_hook("demo")
    del state.installed["demo"]
    mgr._run_post_domain_hook("demo")


def test_stale_and_apply_proxy_hosts(tmp_path: Path, monkeypatch) -> None:
    mgr, state, _ = manager(tmp_path)
    npm = Npm(); npm.hosts = [{"id": 8, "domain_names": ["stale.example.test"]}]
    journal: list[ProxyMutation] = []
    managed = {"keep": {"remote_id": 0}, "stale": {"remote_id": 8}}
    mgr._remove_stale_proxy_hosts(npm, {"keep"}, managed, {8: npm.hosts[0]}, journal)
    assert journal[-1].action == "delete"
    with pytest.raises(ConflictError, match="ya no existe"):
        mgr._remove_stale_proxy_hosts(npm, set(), {"lost": {"remote_id": 99}}, {}, [])

    state.proxy = {"stale": {"app_id": "stale", "domain": "stale.example.test", "remote_id": 8}}
    npm.hosts = [{"id": 8, "domain_names": ["stale.example.test"]}]
    monkeypatch.setattr(mgr, "_assigned_proxy_domains", lambda: {"demo.example.test": "demo"})
    monkeypatch.setattr(mgr, "_proxy_request", lambda *args: ProxyHostRequest("demo.example.test", "demo", 8080, "http", True, "lan", "", 0))
    hooks: list[str] = []
    monkeypatch.setattr(mgr, "_run_post_domain_hook", lambda app_id: hooks.append(app_id))
    mutations: list[ProxyMutation] = []
    mgr._apply_proxy_hosts(npm, 0, mutations)
    assert "demo" in state.proxy and "stale" not in state.proxy and hooks == ["demo"]
    state.proxy.clear()
    npm.hosts.clear()
    mgr._apply_proxy_hosts(npm, 0)  # default journal branch


def test_domain_apply_success_missing_npm_and_rollback_failures(tmp_path: Path, monkeypatch) -> None:
    mgr, state, _ = manager(tmp_path)
    state.installed.clear()
    with pytest.raises(CommandError, match="no está instalado"): mgr.apply()

    state.installed["nginx-proxy-manager"] = installed("nginx-proxy-manager")
    npm = Npm(); pihole = PiHole()
    mgr.npm_factory = lambda: npm; mgr.pihole_factory = lambda: pihole
    monkeypatch.setattr(mgr, "_certificate", lambda npm: (0, 0))
    monkeypatch.setattr(mgr, "_apply_proxy_hosts", lambda *args: None)
    monkeypatch.setattr(mgr, "_write_docs", lambda: None)
    mgr.apply()
    assert npm.closed and any(name == "finish" and value[0][1] == "succeeded" for name, value in state.calls)

    # Success with Pi-hole installed.
    state.installed["pihole"] = installed("pihole")
    npm = Npm(); mgr.npm_factory = lambda: npm
    mgr.apply()
    assert pihole.reconciled is not None

    # Failure after NPM exists: restore NPM, Pi-hole, state, docs, certificate and hooks.
    npm = Npm(); mgr.npm_factory = lambda: npm
    monkeypatch.setattr(mgr, "_certificate", lambda npm: (7, 7))
    monkeypatch.setattr(mgr, "_apply_proxy_hosts", lambda npm, cert, journal: journal.append(ProxyMutation("create", "demo", 1)))
    monkeypatch.setattr(mgr, "_write_docs", lambda: (_ for _ in ()).throw(RuntimeError("primary")))
    monkeypatch.setattr(mgr, "_rollback_proxy_journal", lambda *args: None)
    monkeypatch.setattr(mgr, "_restore_post_domain_hooks", lambda *args: None)
    mgr._restore_docs = lambda value: None
    with pytest.raises(RuntimeError, match="primary"): mgr.apply()
    assert ("delete-cert", 7) in npm.calls

    # Rollback failures produce a composite error and still close NPM.
    npm = Npm(); mgr.npm_factory = lambda: npm
    monkeypatch.setattr(mgr, "_rollback_proxy_journal", lambda *args: (_ for _ in ()).throw(RuntimeError("npm rollback")))
    state.fail_restore_dns = True
    mgr._restore_docs = lambda value: (_ for _ in ()).throw(RuntimeError("docs rollback"))
    with pytest.raises(RollbackError, match="NPM.*Pi-hole.*documentación"):
        mgr.apply()
    assert npm.closed


def test_manager_delegates_docs_and_desired(tmp_path: Path, monkeypatch) -> None:
    mgr, _, _ = manager(tmp_path)
    assert mgr.desired_records()[0].domain == "demo.example.test"
    snapshot = mgr._docs_snapshot()
    mgr._restore_docs(snapshot)
    called: list[bool] = []
    monkeypatch.setattr("homelab.operations.domains.manager.write_domain_docs", lambda *args: called.append(True))
    mgr._write_docs()
    assert called == [True]


def test_domain_remaining_branch_outcomes(tmp_path: Path, monkeypatch) -> None:
    mgr, state, catalog = manager(tmp_path)

    # Documentation skips a known selected module when proxying is disabled,
    # the domain is empty, or access is disabled.
    for proxy_enabled, domain, access in (
        (False, "demo.example.test", "lan"),
        (True, "", "lan"),
        (True, "demo.example.test", "none"),
    ):
        catalog.demo.proxy.enabled = proxy_enabled
        mgr.config["apps"]["demo"].update({"domain": domain, "access": access})
        write_domain_docs(mgr.config, catalog)
    catalog.demo.proxy.enabled = True
    mgr.config["apps"]["demo"].update({"domain": "demo.example.test", "access": "lan"})

    npm = Npm()
    # Created hosts absent from the live snapshot need no deletion.
    mgr._rollback_proxy_journal(npm, [ProxyMutation("create", "new", 77)], {})
    # A restored mutation whose app is not managed still restores remotely.
    mgr._rollback_proxy_journal(
        npm,
        [ProxyMutation("delete", "unknown", 8, {"id": 8, "domain_names": ["x.test"]})],
        {},
    )

    # Failure before NPM creation exercises rollback without an NPM client and
    # the finally path where there is nothing to close.
    mgr.backup.create = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("backup"))
    with pytest.raises(RuntimeError, match="backup"):
        mgr.apply()

    # Failure with NPM but an empty journal skips hook restoration.
    mgr.backup.create = lambda *args, **kwargs: {"backup_id": "b"}
    npm = Npm(); mgr.npm_factory = lambda: npm
    monkeypatch.setattr(mgr, "_certificate", lambda npm: (_ for _ in ()).throw(RuntimeError("certificate")))
    with pytest.raises(RuntimeError, match="certificate"):
        mgr.apply()
    assert npm.closed

    # Pi-hole can return no snapshot; rollback must still restore managed DNS.
    state.installed["pihole"] = installed("pihole")
    pihole = PiHole(); pihole.list_local_records = lambda: None
    mgr.pihole_factory = lambda: pihole
    npm = Npm(); mgr.npm_factory = lambda: npm
    monkeypatch.setattr(mgr, "_certificate", lambda npm: (_ for _ in ()).throw(RuntimeError("after-pihole")))
    with pytest.raises(RuntimeError, match="after-pihole"):
        mgr.apply()

    # Certificate iteration with a non-matching item before a matching item.
    mgr.config["duckdns"] = {"enabled": True, "base_domain": "home.duckdns.org"}
    mgr._read_root_token = lambda: "token"
    monkeypatch.setattr(
        "homelab.operations.domains.manager.DuckDnsClient",
        lambda *args, **kwargs: SimpleNamespace(update=lambda base: None),
    )
    npm.certificates_value = [
        NpmCertificate(1, ("other.example.test",), "letsencrypt"),
        NpmCertificate(2, ("*.home.duckdns.org",), "letsencrypt"),
    ]
    assert DomainManager._certificate(mgr, npm) == (2, 0)

    req = ProxyHostRequest("demo.example.test", "demo", 8080, "http", True, "lan", "", 0)
    npm.update_proxy_host = lambda remote_id, request: {"id": 0}
    with pytest.raises(CommandError, match="no ha confirmado"):
        mgr._reconcile_proxy_host(
            npm,
            "demo",
            req,
            {},
            {5: {"id": 5}},
            {"demo": {"remote_id": 5}},
            [],
        )

    # A stale state item without a remote id is simply removed locally.
    mgr._remove_stale_proxy_hosts(npm, set(), {"local-only": {"remote_id": 0}}, {}, [])
    assert ("remove-proxy", "local-only") in state.calls
