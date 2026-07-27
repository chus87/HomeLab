from __future__ import annotations

import argparse
import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace
from dataclasses import replace
from typing import cast

import httpx
import pytest
import yaml

from homelab.commands.import_compose import _pairs, _review, cmd_import_compose
from homelab.commands.interactive import InteractiveActions
from homelab.errors import ValidationError
from homelab.importer import (
    AccessMode,
    ComposeAnalysis,
    ComposeAnalyzer,
    ComposeSourceLoader,
    ComposeProjectSpec,
    ComposeVariable,
    ImportAnswers,
    ImportComposeService,
    ImportFinding,
    ImportRequest,
    ImportResult,
    ImportWizard,
    ModuleGenerator,
    PortCandidate,
    RiskLevel,
    ServiceSummary,
    SourceDocument,
    StorageCandidate,
    StoragePreference,
    parse_compose,
)
from homelab.importer.analyzer import _blocked_host_source, _mount_parts as analyzer_mount_parts, _parse_port, _sequence, _mapping, _variables
from homelab.importer.generator import (
    _image_with_tag,
    _mapping as generator_mapping,
    _mount_parts,
    _port_key,
    _render_environment,
    _replace_variables,
    _sequence as generator_sequence,
)
from homelab.importer.source import _is_public, _system_resolver
from homelab.importer.wizard import _best_proxy, _default_homepage
from homelab.prompts import ScriptedPrompt
from homelab.use_cases.import_compose import ImportComposeUseCase


def response(status: int = 200, content: bytes = b"services:\n  web:\n    image: nginx:1.27\n", **headers: str) -> httpx.Response:
    normalized = {name.replace("_", "-"): value for name, value in headers.items()}
    return httpx.Response(status, content=content, headers=normalized, request=httpx.Request("GET", "https://example.com/compose.yaml"))


def source_document(content: bytes, *, local: bool = False) -> SourceDocument:
    return SourceDocument(
        source="compose.yaml" if local else "https://example.com/compose.yaml",
        final_source="/tmp/compose.yaml" if local else "https://example.com/compose.yaml",
        content=content,
        sha256="a" * 64,
        local_path=Path("/tmp/compose.yaml") if local else None,
    )


def safe_compose() -> bytes:
    return b"""
name: photo-box
services:
  web:
    image: ghcr.io/example/photo-box:1.2.3
    ports: [\"8080:8080\"]
    volumes:
      - photos:/photos
      - ./config:/config
    environment:
      ADMIN_PASSWORD: unsafe
      APP_USER: ${APP_USER:-photo_box}
    healthcheck:
      test: [CMD, true]
  db:
    image: postgres:16.2
    volumes:
      - db:/var/lib/postgresql/data
volumes:
  photos: {}
  db: {}
"""


def analyse(content: bytes | None = None, *, local: bool = False) -> ComposeAnalysis:
    document = source_document(content or safe_compose(), local=local)
    return ComposeAnalyzer().analyze(document, parse_compose(document.content))


def full_answers(analysis: ComposeAnalysis, *, access: AccessMode = AccessMode.LAN, activate: bool = True) -> ImportAnswers:
    return ImportAnswers(
        app_id="photo-box",
        name="Photo Box",
        description="Galería de fotos privada",
        category="media",
        homepage="https://example.com/",
        access=access,
        proxy_service="web" if access is not AccessMode.NONE else "",
        proxy_port=8080 if access is not AccessMode.NONE else 0,
        storage={item.resource_id: item.recommended for item in analysis.storage},
        variables={},
        image_tags={},
        accepted_risks=frozenset(),
        keep_ports=frozenset(),
        activate=activate,
    )


class DummyUi:
    def __init__(self) -> None:
        self.messages: list[tuple[str, object]] = []

    def header(self, value: str) -> None:
        self.messages.append(("header", value))

    def info(self, value: str) -> None:
        self.messages.append(("info", value))

    def ok(self, value: str) -> None:
        self.messages.append(("ok", value))

    def warning(self, value: str) -> None:
        self.messages.append(("warning", value))

    def table(self, columns: list[str], rows: object) -> None:
        self.messages.append(("table", (columns, list(cast(object, rows)))))

    def json(self, value: object) -> None:
        self.messages.append(("json", value))


# Models and helpers

def test_import_models_mapping_and_properties(tmp_path: Path) -> None:
    finding = ImportFinding("X", RiskLevel.WARNING, "Aviso", "Detalle", "web", "field", True)
    variable = ComposeVariable("TOKEN", "", True, True, "x")
    storage = StorageCandidate("photos", "web", "vol", "/photos", False, "bulk", StoragePreference.NAS, True, "APP_PHOTOS")
    port = PortCandidate("web", 8080, 80, "tcp")
    service = ServiceSummary("web", "nginx:1", "application", (port,), True)
    document = SourceDocument("x", "y", b"z", "0", tmp_path / "x")
    analysis = ComposeAnalysis(document, "app", (service,), (storage,), (port,), (variable,), (finding,), {"services": {}})
    assert finding.to_mapping()["requires_confirmation"] is True
    assert variable.to_mapping()["secret"] is True
    assert storage.to_mapping()["recommended"] == "nas"
    assert port.key() == "web:8080/tcp"
    assert port.to_mapping()["published_port"] == 80
    assert service.to_mapping()["ports"]
    assert analysis.blockers == ()
    assert analysis.confirmations == (finding,)
    assert analysis.proxy_candidates == (port,)
    assert analysis.to_mapping()["blockers"] == 0
    result = ImportResult(analysis, tmp_path / "app", "generated", tmp_path / "report")
    assert result.to_mapping()["module_path"] == str(tmp_path / "app")
    analysed = ImportResult(analysis, None, "analysed", None)
    assert analysed.to_mapping()["report_path"] is None


def test_public_ip_detection() -> None:
    assert _is_public("8.8.8.8")
    assert _is_public("2001:4860:4860::8888")
    for value in ("127.0.0.1", "10.0.0.1", "169.254.1.1", "224.0.0.1", "0.0.0.0", "bad"):
        assert not _is_public(value)


def test_system_resolver_success_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: [(2, 1, 6, "", ("8.8.8.8", 0)), (2, 1, 6, "", ("1.1.1.1", 0))])
    assert _system_resolver("example.com") == ("1.1.1.1", "8.8.8.8")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: (_ for _ in ()).throw(socket.gaierror("bad")))
    with pytest.raises(ValidationError, match="resolver"):
        _system_resolver("bad")


# Source acquisition

def test_source_loader_local_variants(tmp_path: Path) -> None:
    loader = ComposeSourceLoader()
    path = tmp_path / "compose.yaml"
    path.write_bytes(b"services: {web: {image: nginx:1}}")
    loaded = loader.load(str(path))
    assert loaded.local_path == path.resolve()
    assert len(loaded.sha256) == 64
    with pytest.raises(ValidationError, match="al menos"):
        loader.load(str(path), maximum_bytes=100)
    path.write_bytes(b"x" * 2048)
    with pytest.raises(ValidationError, match="límite"):
        loader.load(str(path), maximum_bytes=1024)
    path.write_bytes(b"")
    with pytest.raises(ValidationError, match="vacío"):
        loader.load(str(path))
    directory = tmp_path / "dir"
    directory.mkdir()
    with pytest.raises(ValidationError, match="no está disponible"):
        loader.load(str(directory))
    target = tmp_path / "target"
    target.write_text("x")
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(ValidationError, match="enlace simbólico"):
        loader.load(str(link))


def test_source_loader_remote_success_redirects_and_errors() -> None:
    calls: list[str] = []
    replies = [response(302, b"", location="/final.yaml"), response(content_type="text/yaml")]

    def requester(url: str) -> httpx.Response:
        calls.append(url)
        return replies.pop(0)

    loader = ComposeSourceLoader(resolver=lambda _host: ["8.8.8.8"], requester=requester)
    loaded = loader.load("https://example.com/start")
    assert loaded.final_source == "https://example.com/final.yaml"
    assert len(calls) == 2

    cases = [
        (response(302, b""), "no indica"),
        (response(404), "HTTP 404"),
        (response(content=b"", content_type="text/plain"), "vacío"),
        (response(content=b"x" * 2049, content_type="text/plain"), "supera"),
        (response(content_type="text/html"), "inesperado"),
    ]
    for reply, message in cases:
        with pytest.raises(ValidationError, match=message):
            ComposeSourceLoader(resolver=lambda _host: ["8.8.8.8"], requester=lambda _url, r=reply: r).load(
                "https://example.com/x", maximum_bytes=2048
            )

    redirects = response(302, b"", location="/again")
    with pytest.raises(ValidationError, match="demasiadas"):
        ComposeSourceLoader(resolver=lambda _host: ["8.8.8.8"], requester=lambda _url: redirects).load("https://example.com/x")

    def broken(_url: str) -> httpx.Response:
        raise httpx.ConnectError("boom")

    with pytest.raises(ValidationError, match="descargar"):
        ComposeSourceLoader(resolver=lambda _host: ["8.8.8.8"], requester=broken).load("https://example.com/x")


def test_source_loader_url_policy() -> None:
    loader = ComposeSourceLoader(resolver=lambda _host: ["8.8.8.8"], requester=lambda _url: response())
    with pytest.raises(ValidationError, match="HTTPS"):
        loader.load("http://example.com/x")
    assert loader.load("http://example.com/x", allow_http=True).content
    for url, message in (
        ("ftp://example.com/x", "HTTPS"),
        ("https://user:pass@example.com/x", "credenciales"),
        ("https://example.com/x#fragment", "credenciales"),
        ("https://example.com:8443/x", "puerto"),
        ("https:///x", "credenciales"),
    ):
        with pytest.raises(ValidationError, match=message):
            loader.load(url)
    for addresses in ([], ["127.0.0.1"], ["bad"]):
        with pytest.raises(ValidationError, match="red privada"):
            ComposeSourceLoader(resolver=lambda _host, a=addresses: a, requester=lambda _url: response()).load("https://example.com/x")


def test_default_http_requester(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeStream:
        def __init__(self, status: int = 200, content: tuple[bytes, ...] = (b"services: {}",), **headers: str) -> None:
            self.status_code = status
            self.headers = httpx.Headers({name.replace("_", "-"): value for name, value in headers.items()})
            self.request = httpx.Request("GET", "https://example.com/x")
            self._content = content

        def __enter__(self) -> "FakeStream":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def iter_bytes(self):
            yield from self._content

    streams = [
        FakeStream(),
        FakeStream(302, (), location="/next"),
        FakeStream(404, ()),
        FakeStream(200, (b"x" * 600, b"y" * 600)),
        FakeStream(200, (), content_length="2000"),
        FakeStream(200, (b"ok",), content_length="not-a-number"),
    ]

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            assert kwargs["follow_redirects"] is False

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def stream(self, method: str, url: str) -> FakeStream:
            assert method == "GET" and url == "https://example.com/x"
            return streams.pop(0)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    assert ComposeSourceLoader._request("https://example.com/x", 1024).status_code == 200
    assert ComposeSourceLoader._request("https://example.com/x", 1024).status_code == 302
    assert ComposeSourceLoader._request("https://example.com/x", 1024).status_code == 404
    with pytest.raises(ValidationError, match="supera"):
        ComposeSourceLoader._request("https://example.com/x", 1024)
    with pytest.raises(ValidationError, match="supera"):
        ComposeSourceLoader._request("https://example.com/x", 1024)
    assert ComposeSourceLoader._request("https://example.com/x", 1024).content == b"ok"


# YAML parsing

def test_parse_compose_valid_and_invalid_documents() -> None:
    assert parse_compose(b"services: {web: {image: nginx:1}}")
    invalid = [
        (b"a: 1\n---\nb: 2", "único"),
        (b"- a", "objeto"),
        (b"name: x", "ningún servicio"),
        (b"services: []", "ningún servicio"),
        (b"\xff", "UTF-8"),
        (b"a: [", "YAML"),
        (b"services: {web: {image: nginx}}\x00", "bytes nulos"),
        (b"services:\n  web:\n    image: !!timestamp 2020-01-01", "tipo de dato"),
        (b"services:\n  1: {image: nginx}", "claves"),
    ]
    for raw, message in invalid:
        with pytest.raises(ValidationError, match=message):
            parse_compose(raw)
    aliases = b"services: {web: {image: nginx}}\n" + b"x: &a 1\n" + b"\n".join(b"x%d: *a" % i for i in range(101))
    with pytest.raises(ValidationError, match="anclas"):
        parse_compose(aliases)
    deep: object = {"image": "nginx"}
    for _ in range(42):
        deep = {"x": deep}
    with pytest.raises(ValidationError, match="profunda"):
        parse_compose(yaml.safe_dump({"services": {"web": deep}}).encode())
    many = {str(i): i for i in range(20_001)}
    with pytest.raises(ValidationError, match="demasiados"):
        parse_compose(yaml.safe_dump({"services": {"web": {"image": "nginx", "environment": many}}}).encode())


# Analyzer

def test_analyzer_safe_compose_classifies_storage_ports_variables() -> None:
    analysis = analyse()
    assert analysis.project_name == "photo-box"
    assert {item.role for item in analysis.services} == {"application", "database"}
    assert {item.resource_class for item in analysis.storage} == {"bulk", "config", "database"}
    assert next(item for item in analysis.storage if item.resource_class == "database").network_allowed is False
    assert analysis.ports[0].published_port == 8080
    assert {item.name for item in analysis.variables} == {"APP_USER"}
    assert {item.code for item in analysis.findings} >= {"PUBLISHED_PORT", "NAMED_VOLUME", "LITERAL_SECRET", "NO_HEALTHCHECK"}


def test_analyzer_detects_all_dangerous_features() -> None:
    raw = b"""
name: risky
include: other.yaml
extends: base.yaml
secrets: {x: {file: secret.txt}}
configs: {x: {file: config.txt}}
services:
  bad:
    build: .
    privileged: true
    network_mode: host
    pid: host
    ipc: service:other
    env_file: .env
    label_file: labels
    devices: [/dev/dri:/dev/dri]
    cap_add: [NET_ADMIN]
    security_opt: [apparmor=unconfined, label=role:ROLE]
    use_api_socket: true
    oom_kill_disable: true
    volumes_from: [other]
    sysctls: {net.core.somaxconn: 1024}
    labels: {example.import: true}
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /srv/data:/data
      - type: cluster
        source: x
        target: /x
      - type: tmpfs
        target: /tmp
    ports:
      - target: 53
        published: 53
        protocol: udp
      - 8080
      - "127.0.0.1:8081:81/tcp"
    expose: ["9090"]
    environment:
      SAFE: ok
    container_name: fixed
  worker:
    image: redis:7
    volumes:
      - /etc/localtime:/etc/localtime:ro
"""
    analysis = analyse(raw)
    codes = {item.code for item in analysis.findings}
    assert codes >= {
        "EXTERNAL_INCLUDE", "EXTERNAL_EXTENDS", "EXTERNAL_SECRETS", "EXTERNAL_CONFIGS",
        "BUILD_CONTEXT", "ENV_FILES", "LABEL_FILE", "CUSTOM_NETWORK_MODE",
        "CUSTOM_PID_NAMESPACE", "CUSTOM_IPC_NAMESPACE", "PRIVILEGED_CONTAINER", "DEVICE_ACCESS",
        "ADDED_CAPABILITIES", "DOCKER_SOCKET_ACCESS", "ABSOLUTE_HOST_MOUNT",
        "UNSUPPORTED_MOUNT", "CONTAINER_NAME", "VOLUMES_FROM", "ENGINE_API_ACCESS",
        "OOM_KILL_DISABLED", "CUSTOM_SYSCTLS", "SERVICE_LABELS", "CUSTOM_SECURITY_OPTIONS",
    }
    assert not analysis.blockers
    assert {item.code for item in analysis.confirmations} >= {"ADDED_CAPABILITIES", "CUSTOM_SYSCTLS", "CUSTOM_SECURITY_OPTIONS"}
    assert any(item.protocol == "udp" for item in analysis.ports)
    assert any(item.role == "cache" for item in analysis.services)


def test_analyzer_helpers_and_invalid_shapes() -> None:
    assert _parse_port("80", "web").container_port == 80
    assert _parse_port("8080:80/udp", "web").published_port == 8080
    assert _parse_port({"target": 80, "published": None}, "web").container_port == 80
    for value in ("x", "1:bad", "80/sctp", {"target": "80"}, {"target": 80, "published": "80"}):
        with pytest.raises(ValidationError):
            _parse_port(value, "web")
    with pytest.raises(ValidationError):
        _mapping([], label="x")
    with pytest.raises(ValidationError):
        _sequence("x", label="x")
    assert _sequence(None, label="x") == []
    variables = _variables("${A:-x} ${B-x} ${C:?x} ${D?x} ${E} ${TOKEN}", "demo")
    by_name = {item.name: item for item in variables}
    assert by_name["A"].default == "x"
    assert by_name["C"].required
    assert by_name["TOKEN"].secret


def test_analyzer_more_storage_roles_and_no_web_port() -> None:
    raw = b"""
services:
  cache:
    image: valkey/valkey:8
    volumes: [cache:/data]
  worker:
    image: example/worker:1
    volumes:
      - logs:/var/log/app
      - settings:/settings
      - work:/workspace
    expose: [12345]
volumes: {cache: {}, logs: {}, settings: {}, work: {}}
"""
    analysis = analyse(raw)
    assert {item.resource_class for item in analysis.storage} == {"cache", "logs", "config", "application"}
    assert any(item.code == "NO_OBVIOUS_WEB_PORT" for item in analysis.findings)


# Wizard

def test_wizard_rejects_blockers_and_invalid_id() -> None:
    blocked = analyse(b"services: {web: {environment: {X: y}}}")
    with pytest.raises(ValidationError, match="incompleto"):
        ImportWizard(ScriptedPrompt([])).resolve(blocked, ImportRequest(source="x"))
    with pytest.raises(ValidationError, match="minúsculas"):
        ImportWizard(ScriptedPrompt(["BAD ID"])).resolve(analyse(), ImportRequest(source="x"))


def test_wizard_full_human_flow_and_forced_database() -> None:
    analysis = analyse()
    notices: list[str] = []
    prompt = ScriptedPrompt([
        "photo-box", "Photo Box", "Fotos privadas", "https://example.com/",
        "lan", "web:8080/tcp", "nas", "local", True,
    ])
    answers = ImportWizard(prompt, notices.append).resolve(analysis, ImportRequest(source="x", category="media"))
    assert answers.access is AccessMode.LAN
    assert answers.storage["photos"] is StoragePreference.NAS
    assert answers.storage["data"] is StoragePreference.LOCAL
    assert answers.activate is True
    assert notices and "base de datos" in notices[0]


def test_wizard_manual_proxy_required_variables_images_and_risks() -> None:
    raw = b"""
name: demo
services:
  app:
    image: example/app:latest
    environment:
      REQUIRED: ${REQUIRED:?needed}
    cap_add: [NET_ADMIN]
    volumes: [data:/data]
volumes: {data: {}}
"""
    analysis = analyse(raw)
    prompt = ScriptedPrompt([
        "demo", "Demo", "Aplicación", "https://example.com/", "public",
        "app", "8088", "preserve", "local", "value", "1.2.3", False,
    ])
    answers = ImportWizard(prompt).resolve(analysis, ImportRequest(source="x"))
    assert answers.proxy_service == "app"
    assert answers.proxy_port == 8088
    assert answers.variables["REQUIRED"] == "value"
    assert answers.image_tags["app"] == "1.2.3"
    assert "ADDED_CAPABILITIES" in answers.accepted_risks
    assert not answers.activate


def test_wizard_errors_for_proxy_storage_variable_image_and_risk() -> None:
    analysis = analyse(b"services: {web: {image: nginx:1, volumes: [data:/config]}}\nvolumes: {data: {}}")
    with pytest.raises(ValidationError, match="servicio y un puerto"):
        ImportWizard(ScriptedPrompt(["a", "A", "D", "https://e.test/", "lan", "", "0"])).resolve(analysis, ImportRequest(source="x"))

    forbidden = ComposeAnalysis(
        analysis.source, analysis.project_name, analysis.services,
        (StorageCandidate("db", "web", "x", "/db", False, "database", StoragePreference.LOCAL, False, "DB_LOC"),),
        analysis.ports, analysis.variables, analysis.findings, analysis.compose,
    )
    request = ImportRequest(source="x", app_id="a", name="A", description="D", homepage="https://e.test/", access=AccessMode.NONE, storage={"db": StoragePreference.NAS}, activate=True)
    with pytest.raises(ValidationError, match="no puede"):
        ImportWizard(ScriptedPrompt([])).resolve(forbidden, request)

    required = analyse(b"services: {web: {image: nginx:1, environment: {VALUE: '${VALUE:?x}'}}}")
    request = ImportRequest(source="x", app_id="a", name="A", description="D", homepage="https://e.test/", access=AccessMode.NONE, activate=True)
    with pytest.raises(ValidationError, match="Falta"):
        ImportWizard(ScriptedPrompt([""])).resolve(required, request)

    latest = analyse(b"services: {web: {image: nginx:latest}}")
    with pytest.raises(ValidationError, match="etiqueta concreta"):
        ImportWizard(ScriptedPrompt([""])).resolve(latest, request)

    risk = analyse(b"services: {web: {image: nginx:1, cap_add: [NET_ADMIN]}}")
    with pytest.raises(ValidationError, match="ADDED_CAPABILITIES"):
        ImportWizard(ScriptedPrompt(["cancel"])).resolve(risk, request)


def test_wizard_prefilled_and_local_homepage() -> None:
    analysis = analyse(local=True)
    request = ImportRequest(
        source="x", app_id="photo-box", name="Photo", description="D", category="media",
        homepage="https://home.test/", access=AccessMode.NONE,
        storage={item.resource_id: item.recommended for item in analysis.storage},
        variables={"X": "y"}, accepted_risks=frozenset(), activate=True,
    )
    answers = ImportWizard(ScriptedPrompt([])).resolve(analysis, request)
    assert answers.homepage == "https://home.test/"


# Generator

def test_generator_helpers() -> None:
    answers = ImportAnswers("a", "A", "D", "other", "https://e.test/", AccessMode.NONE, "", 0, {}, {"X": "value"}, {"web": "2.0"}, frozenset(), frozenset(), False)
    assert _replace_variables("${X} ${Y:-d} ${Z:?x}", answers, secret_names={"Z"}) == "value d ${Z:?Define Z}"
    assert _image_with_tag("nginx", "web", answers) == "nginx:2.0"
    assert _image_with_tag("nginx:latest", "web", answers) == "nginx:2.0"
    assert _image_with_tag("nginx:1", "web", answers) == "nginx:1"
    assert _image_with_tag("nginx@sha256:abc", "web", answers) == "nginx@sha256:abc"
    missing = ImportAnswers("a", "A", "D", "other", "https://e.test/", AccessMode.NONE, "", 0, {}, {}, {}, frozenset(), frozenset(), False)
    with pytest.raises(ValidationError):
        _image_with_tag("nginx", "web", missing)
    with pytest.raises(ValidationError):
        _image_with_tag("nginx:latest", "web", missing)
    assert _port_key("web", 80) == "web:80/tcp"
    assert _port_key("web", "8080:80/udp") == "web:80/udp"
    assert _port_key("web", {"target": 81}) == "web:81/tcp"
    assert _mount_parts("data:/x:ro") == ("volume", "data", "/x", True)
    assert _mount_parts("./data:/x")[:3] == ("bind", "./data", "/x")
    assert _mount_parts("/x") == ("volume", "", "/x", False)
    assert _mount_parts({"type": "tmpfs", "target": "/tmp"})[0] == "tmpfs"
    with pytest.raises(ValidationError):
        generator_mapping([], label="x")
    with pytest.raises(ValidationError):
        generator_sequence("x", label="x")
    assert generator_sequence(None, label="x") == []
    secrets: set[str] = set()
    env = _render_environment({"PASSWORD": "literal", "X": "${X:-d}", "N": 1}, answers, secrets)
    assert cast(dict[str, object], env)["PASSWORD"] == "${PASSWORD:?Define PASSWORD}"
    assert "PASSWORD" in secrets
    listed = _render_environment(["TOKEN=literal", "X=${X:-d}", 1], answers, secrets)
    assert cast(list[object], listed)[0] == "TOKEN=${TOKEN:?Define TOKEN}"
    assert _render_environment("unchanged", answers, secrets) == "unchanged"


def test_generator_success_dry_run_existing_and_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    analysis = analyse()
    answers = full_answers(analysis)
    apps = tmp_path / "apps"
    generator = ModuleGenerator(apps, tmp_path / "cache")
    dry_path, dry_report = generator.generate(analysis, answers, dry_run=True)
    assert dry_path == apps / "photo-box"
    assert dry_report.name == "IMPORT_REPORT.md"
    destination, report = generator.generate(analysis, answers)
    assert destination.is_dir() and report.is_file()
    compose = yaml.safe_load((destination / "compose.yaml").read_text())
    assert "ports" not in compose["services"]["web"]
    assert compose["services"]["web"]["volumes"][0]["type"] == "bind"
    assert "no-new-privileges:true" in compose["services"]["web"]["security_opt"]
    assert compose["networks"]["backend"]["internal"] is True
    manifest = json.loads((destination / "app.json").read_text())
    assert manifest["status"] == "active"
    assert manifest["storage"][0]["preferred"] == "nas"
    assert (destination / "hooks/backup.sh").stat().st_mode & 0o111
    machine_report = json.loads((destination / "IMPORT_REPORT.json").read_text())
    assert machine_report["source"]["sha256"] == analysis.source.sha256
    assert machine_report["application"]["access"] == "lan"
    assert machine_report["risk_decisions"] == []
    with pytest.raises(ValidationError, match="Ya existe"):
        generator.generate(analysis, answers)

    broken_answers = ImportAnswers(**{**answers.__dict__}) if hasattr(answers, "__dict__") else answers
    other_apps = tmp_path / "other-apps"
    broken = ModuleGenerator(other_apps, tmp_path / "other-cache")
    monkeypatch.setattr("homelab.importer.generator.load_module", lambda _path: (_ for _ in ()).throw(ValidationError("bad")))
    with pytest.raises(ValidationError, match="bad"):
        broken.generate(analysis, broken_answers)
    assert not list((tmp_path / "other-cache").glob("import-*"))


def test_generator_no_access_no_storage_capabilities_and_keep_port(tmp_path: Path) -> None:
    raw = b"""
name: simple
services:
  web:
    image: nginx:1.27
    ports:
      - target: 80
        published: 8080
    cap_add: [CHOWN]
    labels: {remove.me: true}
    links: [legacy]
    pull_policy: always
    volumes:
      - type: tmpfs
        target: /tmp
      - /etc/localtime:/etc/localtime:ro
"""
    analysis = analyse(raw)
    answers = ImportAnswers(
        "simple", "Simple", "Simple app", "other", "https://example.com/", AccessMode.NONE,
        "", 0, {}, {}, {}, frozenset({"ADDED_CAPABILITIES"}), frozenset({"web:80/tcp"}), False,
    )
    destination, _ = ModuleGenerator(tmp_path / "apps", tmp_path / "cache").generate(analysis, answers)
    compose = yaml.safe_load((destination / "compose.yaml").read_text())
    assert compose["services"]["web"]["ports"]
    assert "labels" not in compose["services"]["web"]
    assert "links" not in compose["services"]["web"]
    assert "pull_policy" not in compose["services"]["web"]
    assert "proxy" not in compose["networks"]
    manifest = json.loads((destination / "app.json").read_text())
    assert manifest["status"] == "draft"
    assert manifest["backup"]["supported"] is False
    assert manifest["security"]["capabilities"] == ["CHOWN"]
    assert not (destination / "hooks/backup.sh").exists()


def test_generator_report_without_findings_and_image_errors(tmp_path: Path) -> None:
    analysis = ComposeAnalysis(source_document(b""), "a", (), (), (), (), (), ComposeProjectSpec("a", (), {"services": {}}))
    answers = ImportAnswers("a", "A", "D", "other", "https://e.test/", AccessMode.NONE, "", 0, {}, {}, {}, frozenset(), frozenset(), False)
    report = ModuleGenerator._report(analysis, answers)
    assert "No se han encontrado" in report
    versions = ModuleGenerator._versions(analysis, answers, {"services": {"web": {}}})
    assert versions["images"] == []


# Service/use case/CLI adapter

def test_service_and_use_case_execute(tmp_path: Path) -> None:
    compose_path = tmp_path / "compose.yaml"
    compose_path.write_bytes(safe_compose())
    request = ImportRequest(
        source=str(compose_path), app_id="photo-box", name="Photo Box", description="Fotos",
        homepage="https://example.com/", access=AccessMode.NONE,
        storage={"photos": StoragePreference.NAS, "config": StoragePreference.LOCAL, "data": StoragePreference.LOCAL},
        activate=True,
    )
    service = ImportComposeService(apps_dir=tmp_path / "apps", cache_dir=tmp_path / "cache")
    reviewed: list[ComposeAnalysis] = []
    notices: list[str] = []
    result = service.execute(request, prompt=ScriptedPrompt([]), notify=notices.append, review=reviewed.append)
    assert result.status == "generated" and reviewed
    second = ImportComposeUseCase(ImportComposeService(apps_dir=tmp_path / "apps2", cache_dir=tmp_path / "cache2"))
    dry_result = second.execute(request, prompt=ScriptedPrompt([]), dry_run=True)
    assert dry_result.module_path == tmp_path / "apps2/photo-box"
    assert dry_result.status == "analysed"


def test_pairs_and_review() -> None:
    assert _pairs(["A=1", " B = two "], label="x") == {"A": "1", "B": "two"}
    with pytest.raises(ValidationError, match="formato"):
        _pairs(["bad"], label="x")
    ui = DummyUi()
    runtime = SimpleNamespace(ui=ui)
    _review(cast(object, runtime), analyse())
    assert any(kind == "table" for kind, _ in ui.messages)
    reviewed = analyse(b"services: {web: {build: .}}")
    _review(cast(object, runtime), reviewed)
    assert any(kind == "ok" for kind, _ in ui.messages)
    assert any(kind == "table" for kind, _ in ui.messages)


def test_cmd_import_compose_builds_request_and_outputs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    analysis = analyse()
    result = ImportResult(analysis, tmp_path / "apps/demo", "generated", tmp_path / "apps/demo/IMPORT_REPORT.md")
    captured: dict[str, object] = {}

    class UseCase:
        def execute(self, request: ImportRequest, **kwargs: object) -> ImportResult:
            captured["request"] = request
            cast(object, kwargs["review"])(analysis)
            cast(object, kwargs["notify"])("nota")
            return result

    ui = DummyUi()
    runtime = SimpleNamespace(
        ui=ui,
        context=SimpleNamespace(non_interactive=True, assume_yes=True, dry_run=False, output_json=False, output_json_lines=False),
        application=SimpleNamespace(import_compose=UseCase()),
    )
    args = argparse.Namespace(
        source="x", import_app_id="demo", import_name="Demo", import_description="Desc",
        import_category="other", import_homepage="https://e.test/", import_access="none",
        import_proxy_service=None, import_proxy_port=None, import_storage=["data=local"],
        import_value=["X=1"], import_image_tag=["web=1"], import_accept_risk=["R"],
        import_keep_port=["web:80/tcp"], import_activate=True, import_allow_http=False,
        import_max_bytes=2048,
    )
    assert cmd_import_compose(cast(object, runtime), args) == 0
    request = cast(ImportRequest, captured["request"])
    assert request.storage["data"] is StoragePreference.LOCAL
    assert any(kind == "ok" for kind, _ in ui.messages)

    runtime.context.output_json = True
    assert cmd_import_compose(cast(object, runtime), args) == 0
    assert any(kind == "json" for kind, _ in ui.messages)
    runtime.context.output_json = False
    runtime.context.dry_run = True
    assert cmd_import_compose(cast(object, runtime), args) == 0
    with pytest.raises(ValidationError, match="local o nas"):
        args.import_storage = ["data=bad"]
        cmd_import_compose(cast(object, runtime), args)


# Coverage and behavioural closure for the assisted importer

def test_analyzer_remaining_safe_edges() -> None:
    assert analyzer_mount_parts("/data", "web") == ("volume", "", "/data", False)
    with pytest.raises(ValidationError, match="sin ruta"):
        analyzer_mount_parts({"type": "volume", "source": "data"}, "web")
    assert _blocked_host_source("/run/docker.sock")
    variables = _variables("${TZ} ${APP_USER} ${APP_DB} ${A:-x} ${A:?required}", "my-app")
    by_name = {item.name: item for item in variables}
    assert by_name["TZ"].suggested == "Europe/Madrid"
    assert by_name["APP_USER"].suggested == "my_app"
    assert by_name["APP_DB"].suggested == "my_app"
    assert by_name["A"].required is True
    unchanged = _variables("${A} ${A:-x}", "my-app")
    assert unchanged[0].required is True and unchanged[0].default == ""

    raw = b"""
services:
  web:
    image: nginx:1.27
    ports: ["80:80"]
    expose: [80]
    volumes:
      - first:/one/data
      - second:/two/data
volumes: {first: {}, second: {}}
"""
    analysis = analyse(raw)
    assert len(analysis.ports) == 1
    assert {item.resource_id for item in analysis.storage} == {"data", "data-2"}


def test_wizard_remaining_decision_edges() -> None:
    local_analysis = analyse(local=True)
    assert _default_homepage(local_analysis) == "https://example.invalid/"
    empty_analysis = ComposeAnalysis(source_document(b""), "empty", (), (), (), (), (), ComposeProjectSpec("empty", (), {"services": {}}))
    assert _best_proxy(empty_analysis) == ("", 0)

    base = analyse(b"services: {web: {image: nginx:1, volumes: [config:/config]}}\nvolumes: {config: {}}")
    invalid_proxy = ImportRequest(
        source="x", app_id="app", name="App", description="D", homepage="https://e.test/",
        access=AccessMode.LAN, proxy_service="web", proxy_port=0, activate=True,
    )
    with pytest.raises(ValidationError, match="servicio y un puerto"):
        ImportWizard(ScriptedPrompt([])).resolve(base, invalid_proxy)

    forbidden_prompt = ImportRequest(
        source="x", app_id="app", name="App", description="D", homepage="https://e.test/",
        access=AccessMode.NONE, activate=True,
    )
    with pytest.raises(ValidationError, match="unidad de red"):
        ImportWizard(ScriptedPrompt(["nas"])).resolve(base, forbidden_prompt)

    risk = analyse(b"services: {web: {image: nginx:1, cap_add: [NET_ADMIN]}}")
    accepted = replace(
        forbidden_prompt,
        accepted_risks=frozenset({"ADDED_CAPABILITIES"}),
    )
    answers = ImportWizard(ScriptedPrompt([])).resolve(risk, accepted)
    assert "ADDED_CAPABILITIES" in answers.accepted_risks


def test_generator_remaining_transform_edges(tmp_path: Path) -> None:
    answers = ImportAnswers(
        "edge", "Edge", "D", "other", "https://e.test/", AccessMode.LAN,
        "web", 80, {}, {}, {}, frozenset(), frozenset(), False,
    )
    assert _replace_variables("${UNKNOWN}", answers, secret_names=set()) == "${UNKNOWN}"

    raw = b"""
name: edge
services:
  web:
    image: nginx:1.27
    expose: [80]
    volumes: [ghost:/ghost]
volumes: {ghost: {}}
"""
    analysed = analyse(raw)
    # Simulate a previously reviewed mount being removed from the decision set.
    without_storage = replace(analysed, storage=())
    generator = ModuleGenerator(tmp_path / "apps", tmp_path / "cache")
    transformed, _, _ = generator._transform_compose(without_storage, answers)
    web = cast(dict[str, object], cast(dict[str, object], transformed["services"])["web"])
    assert web["expose"] == ["80"]
    assert "volumes" not in web

    no_access = replace(answers, access=AccessMode.NONE, proxy_service="", proxy_port=0)
    empty_expose = analyse(b"services: {web: {image: nginx:1.27, expose: []}}")
    transformed, _, _ = generator._transform_compose(empty_expose, no_access)
    web = cast(dict[str, object], cast(dict[str, object], transformed["services"])["web"])
    assert "expose" not in web

    variable_analysis = replace(
        empty_expose,
        variables=(
            ComposeVariable("TZ", "", False, False),
            ComposeVariable("PROXY_NETWORK", "", False, False),
            ComposeVariable("TOKEN", "", True, True),
            ComposeVariable("OPTIONAL", "", False, False),
        ),
    )
    hook = generator._configure_hook(variable_analysis, no_access, {"TOKEN"})
    assert "hook_secret_get TOKEN" in hook
    assert "OPTIONAL=" not in hook


def test_review_without_findings_and_json_lines(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    empty = ComposeAnalysis(source_document(b""), "empty", (), (), (), (), (), ComposeProjectSpec("empty", (), {"services": {}}))
    ui = DummyUi()
    _review(cast(object, SimpleNamespace(ui=ui)), empty)
    assert not any(kind == "table" for kind, _ in ui.messages)
    assert any(kind == "ok" for kind, _ in ui.messages)

    result = ImportResult(empty, None, "analysed", None)
    class UseCase:
        def execute(self, _request: ImportRequest, **kwargs: object) -> ImportResult:
            cast(object, kwargs["review"])(empty)
            return result
    runtime = SimpleNamespace(
        ui=ui,
        context=SimpleNamespace(non_interactive=True, assume_yes=True, dry_run=True, output_json=False, output_json_lines=True),
        application=SimpleNamespace(import_compose=UseCase()),
    )
    args = argparse.Namespace(
        source="x", import_app_id=None, import_name=None, import_description=None,
        import_category="other", import_homepage=None, import_access=None,
        import_proxy_service=None, import_proxy_port=None, import_storage=[], import_value=[],
        import_image_tag=[], import_accept_risk=[], import_keep_port=[], import_activate=False,
        import_allow_http=False, import_max_bytes=2048,
    )
    assert cmd_import_compose(cast(object, runtime), args) == 0
    assert any(kind == "json" for kind, _ in ui.messages)


def test_interactive_import_compose_human_flow(tmp_path: Path) -> None:
    analysis = analyse()
    result = ImportResult(analysis, tmp_path / "apps/photo-box", "generated", tmp_path / "apps/photo-box/IMPORT_REPORT.md")
    reviewed: list[bool] = []
    class UseCase:
        def execute(self, request: ImportRequest, **kwargs: object) -> ImportResult:
            assert request.source == "https://example.com/compose.yaml"
            cast(object, kwargs["review"])(analysis)
            cast(object, kwargs["notify"])("Base de datos: SSD local")
            reviewed.append(True)
            return result
    ui = DummyUi()
    runtime = SimpleNamespace(
        ui=ui,
        context=SimpleNamespace(dry_run=False),
        application=SimpleNamespace(import_compose=UseCase()),
    )
    InteractiveActions(cast(object, runtime), ScriptedPrompt(["https://example.com/compose.yaml"])).import_compose()
    assert reviewed and any(kind == "table" for kind, _ in ui.messages)
    assert any(kind == "ok" for kind, _ in ui.messages)

    runtime.context.dry_run = True
    InteractiveActions(cast(object, runtime), ScriptedPrompt(["https://example.com/compose.yaml"])).import_compose()
    no_findings = ComposeAnalysis(source_document(b""), "empty", (), (), (), (), (), ComposeProjectSpec("empty", (), {"services": {}}))
    quiet_result = ImportResult(no_findings, None, "analysed", None)
    class QuietUseCase:
        def execute(self, _request: ImportRequest, **kwargs: object) -> ImportResult:
            cast(object, kwargs["review"])(no_findings)
            return quiet_result
    runtime.application = SimpleNamespace(import_compose=QuietUseCase())
    InteractiveActions(cast(object, runtime), ScriptedPrompt(["https://example.com/quiet.yaml"])).import_compose()

    with pytest.raises(ValidationError, match="URL o una ruta"):
        InteractiveActions(cast(object, runtime), ScriptedPrompt([""])).import_compose()
