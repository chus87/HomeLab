from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from homelab.commands.import_compose import _request, cmd_refresh_compose
from homelab.errors import ValidationError
from homelab.importer import (
    AccessMode,
    AssociatedFileBundle,
    AssociatedFileKind,
    AssociatedFileReference,
    AssociatedFileResolver,
    BackupStrategyKind,
    BackupStrategyRegistry,
    ChangeRisk,
    ComposeAnalysis,
    ComposeAnalyzer,
    ComposeProjectSpec,
    ComposeServiceSpec,
    ComposeSourceLoader,
    DecisionAction,
    EnvironmentFileFormat,
    EnvironmentFileReference,
    EnvironmentFileResolver,
    ImportAnswers,
    ImportCache,
    ImportChange,
    ImportComposeService,
    ImportFinding,
    ImportPerformanceBudget,
    ImportRequest,
    ImportSession,
    ImportSessionStore,
    ImportState,
    ImportWizard,
    ModuleGenerator,
    RiskDecision,
    RiskLevel,
    ServiceSummary,
    SourceDocument,
    StorageCandidate,
    StoragePreference,
    default_rule_engine,
    diff_mappings,
    merge_compose_documents,
    parse_compose,
    parse_environment_file,
)
from homelab.importer.merge import _merge_values, _stable_key
from homelab.importer.rules import FieldPresenceRule, RuleContext, RuleEngine, decisions_by_key
from homelab.importer.typed_compose import EnvironmentFileScope
from homelab.prompts import ScriptedPrompt
from homelab.use_cases.import_compose import ImportComposeUseCase


def doc(content: bytes, path: Path | None = None, source: str = "local") -> SourceDocument:
    import hashlib
    return SourceDocument(source, source, content, hashlib.sha256(content).hexdigest(), path)


def analyse(raw: bytes, *, path: Path | None = None, profiles: frozenset[str] = frozenset()) -> ComposeAnalysis:
    source = doc(raw, path)
    mapping = parse_compose(raw)
    project = ComposeProjectSpec.from_mapping(mapping, sources=(source.final_source,), active_profiles=profiles)
    return ComposeAnalyzer().analyze(source, project)


def basic_raw() -> bytes:
    return b"services:\n  web:\n    image: nginx:1.27\n    ports: ['8080:80']\n"


def fixed_request(source: str, **kwargs: object) -> ImportRequest:
    values = dict(
        source=source,
        app_id="demo",
        name="Demo",
        description="Aplicacion de prueba",
        homepage="https://example.test/",
        access=AccessMode.NONE,
        activate=False,
    )
    values.update(kwargs)
    return ImportRequest(**values)  # type: ignore[arg-type]


def test_typed_compose_all_variants_and_errors() -> None:
    direct = EnvironmentFileReference.from_raw(".env", service="web")
    mapped = EnvironmentFileReference.from_raw({"path": "raw.env", "required": False, "format": "raw"}, service="web")
    assert direct.scope is EnvironmentFileScope.SERVICE
    assert mapped.format is EnvironmentFileFormat.RAW and not mapped.required
    assert mapped.to_mapping()["services"] == ["web"]
    for value in (3, {1: "x"}, {"required": True}, {"path": "x", "required": "yes"}, {"path": "x", "format": "bad"}):
        with pytest.raises(ValidationError):
            EnvironmentFileReference.from_raw(value, service="web")

    service = ComposeServiceSpec.from_mapping("web", {"image": None, "profiles": "gpu", "env_file": [".env", {"path": "x.env"}]})
    assert service.image == "" and service.profiles == ("gpu",) and len(service.environment_files) == 2
    assert service.to_mapping()["profiles"] == "gpu"
    for value in ([], {1: {}}, {"image": 1}, {"profiles": [1]}, {"env_file": 4}):
        with pytest.raises(ValidationError):
            ComposeServiceSpec.from_mapping("bad", value)

    raw = {"name": "demo", "services": {"web": {"image": "nginx:1", "env_file": ".env"}, "gpu": {"image": "x:1", "profiles": ["gpu"]}}}
    project = ComposeProjectSpec.from_mapping(raw, sources=("a",), active_profiles=frozenset())
    assert [item.name for item in project.services] == ["web"]
    assert project.service("web").image == "nginx:1"
    assert len(project.environment_files) == 1
    copy_map = project.to_mapping(); copy_map["name"] = "changed"
    assert project.name == "demo"
    with pytest.raises(ValidationError, match="no existe"):
        project.service("missing")
    assert len(ComposeProjectSpec.from_mapping(raw, active_profiles=frozenset({"gpu"})).services) == 2
    for invalid in ({}, {"services": {}}, {"services": {1: {}}}):
        with pytest.raises(ValidationError):
            ComposeProjectSpec.from_mapping(invalid)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="ningún servicio activo"):
        ComposeProjectSpec.from_mapping({"services": {"gpu": {"image": "x", "profiles": ["gpu"]}}})


def test_merge_documents_is_deterministic_and_validates() -> None:
    assert _stable_key({"b": 1, "a": 2}) == '{"a":2,"b":1}'
    assert _merge_values({"x": {"a": 1}, "l": [1]}, {"x": {"b": 2}, "l": [1, 2]}) == {"x": {"a": 1, "b": 2}, "l": [1, 2]}
    assert _merge_values("a", "b") == "b"
    result = merge_compose_documents(({"services": {"web": {"image": "a"}}, "x": [1]}, {"services": {"web": {"ports": [80]}}, "x": [1, 2]}))
    assert result["services"]["web"]["ports"] == [80]  # type: ignore[index]
    with pytest.raises(ValidationError):
        merge_compose_documents(())


def test_environment_parser_and_resolver(tmp_path: Path) -> None:
    parsed = parse_environment_file("# c\nexport A=one # comment\nB='two three'\nC=\"line\\nnext\"\n")
    assert parsed == {"A": "one", "B": "two three", "C": "line\nnext"}
    assert parse_environment_file("RAW= x # y ", raw=True)["RAW"] == " x # y"
    for text in ("BROKEN", "1BAD=x"):
        with pytest.raises(ValidationError):
            parse_environment_file(text)

    root = tmp_path / "env"; root.mkdir()
    (root / ".env").write_text("A=1\nAPP_SECRET=hidden\n", encoding="utf-8")
    os.chmod(root / ".env", 0o644)
    refs = (
        EnvironmentFileReference(".env", EnvironmentFileScope.PROJECT),
        EnvironmentFileReference("optional.env", EnvironmentFileScope.SERVICE, ("web",), False),
    )
    bundle = EnvironmentFileResolver().resolve(refs, root=root)
    assert bundle.values["A"] == "1" and bundle.secret_names == {"APP_SECRET"}
    assert bundle.files[0].insecure_permissions
    assert bundle.to_mapping()["value_names"] == ["A", "APP_SECRET"]
    assert bundle.files[0].to_mapping()["path"] == ".env"

    with pytest.raises(ValidationError, match="Falta"):
        EnvironmentFileResolver().resolve((EnvironmentFileReference("missing", EnvironmentFileScope.PROJECT),), root=root)
    directory = root / "dir"; directory.mkdir()
    with pytest.raises(ValidationError, match="archivo regular"):
        EnvironmentFileResolver().resolve((EnvironmentFileReference("dir", EnvironmentFileScope.PROJECT),), root=root)
    (root / "big").write_bytes(b"x" * 10)
    with pytest.raises(ValidationError, match="supera"):
        EnvironmentFileResolver(maximum_bytes=2).resolve((EnvironmentFileReference("big", EnvironmentFileScope.PROJECT),), root=root)
    (root / "bad").write_bytes(b"\xff")
    with pytest.raises(ValidationError, match="UTF-8"):
        EnvironmentFileResolver().resolve((EnvironmentFileReference("bad", EnvironmentFileScope.PROJECT),), root=root)
    outside = tmp_path / "outside"; outside.write_text("A=1")
    (root / "link").symlink_to(outside)
    with pytest.raises(ValidationError, match="enlace"):
        EnvironmentFileResolver().resolve((EnvironmentFileReference("link", EnvironmentFileScope.PROJECT),), root=root)
    with pytest.raises(ValidationError, match="sale"):
        EnvironmentFileResolver().resolve((EnvironmentFileReference("../outside", EnvironmentFileScope.PROJECT),), root=root)


def test_associated_files_resolver_copy_and_guards(tmp_path: Path) -> None:
    root = tmp_path / "files"; root.mkdir()
    (root / "config.yml").write_text("x: 1")
    (root / "secret.txt").write_text("secret")
    build = root / "build"; build.mkdir(); (build / "Dockerfile").write_text("FROM scratch")
    refs = (
        AssociatedFileReference("config.yml", AssociatedFileKind.CONFIG, "web"),
        AssociatedFileReference("secret.txt", AssociatedFileKind.SECRET, "web"),
        AssociatedFileReference("build", AssociatedFileKind.BUILD, "web"),
        AssociatedFileReference("optional", AssociatedFileKind.LABEL, required=False),
    )
    bundle = AssociatedFileResolver().resolve(refs, root=root)
    assert len(bundle.files) == 3 and bundle.to_mapping()["files"]
    destination = tmp_path / "out"; bundle.copy_public(destination)
    assert (destination / "config.yml").is_file()
    assert not (destination / "secret.txt").exists()
    assert (destination / "web-build/Dockerfile").is_file()
    assert AssociatedFileReference("x", AssociatedFileKind.CONFIG).to_mapping()["kind"] == "config"
    assert bundle.files[0].to_mapping()["size_bytes"] > 0

    with pytest.raises(ValidationError, match="Falta"):
        AssociatedFileResolver().resolve((AssociatedFileReference("missing", AssociatedFileKind.CONFIG),), root=root)
    outside = tmp_path / "outside"; outside.write_text("x")
    (root / "link").symlink_to(outside)
    with pytest.raises(ValidationError, match="enlace"):
        AssociatedFileResolver().resolve((AssociatedFileReference("link", AssociatedFileKind.CONFIG),), root=root)
    with pytest.raises(ValidationError, match="sale"):
        AssociatedFileResolver().resolve((AssociatedFileReference("../outside", AssociatedFileKind.CONFIG),), root=root)
    with pytest.raises(ValidationError, match="límite"):
        AssociatedFileResolver(maximum_total_bytes=1).resolve((AssociatedFileReference("config.yml", AssociatedFileKind.CONFIG),), root=root)
    with pytest.raises(ValidationError, match="demasiados"):
        AssociatedFileResolver(maximum_files=0).resolve((AssociatedFileReference("build", AssociatedFileKind.BUILD),), root=root)
    inner_link = build / "link"; inner_link.symlink_to(outside)
    with pytest.raises(ValidationError, match="enlace"):
        AssociatedFileResolver().resolve((AssociatedFileReference("build", AssociatedFileKind.BUILD),), root=root)
    inner_link.unlink()
    fifo = root / "fifo"
    if hasattr(os, "mkfifo"):
        os.mkfifo(fifo)
        with pytest.raises(ValidationError, match="no es un archivo"):
            AssociatedFileResolver().resolve((AssociatedFileReference("fifo", AssociatedFileKind.CONFIG),), root=root)


def test_rules_decisions_and_engine() -> None:
    ctx = RuleContext("web", "privileged", True)
    assert len(ctx.fingerprint) == 64
    rule = FieldPresenceRule("X", "t", "e", (DecisionAction.REMOVE,), DecisionAction.REMOVE)
    assert rule.evaluate(RuleContext("w", "x", False)) is None
    result = rule.evaluate(ctx); assert result and result.code == "X"
    engine = RuleEngine({"privileged": (rule,)})
    assert len(engine.evaluate("web", {"privileged": True})) == 1
    assert len(default_rule_engine().evaluate("web", {"privileged": True, "build": ".", "oom_kill_disable": True})) == 3
    decision = RiskDecision("X", "web", "field", DecisionAction.PRESERVE, "hash", "needed")
    assert decision.key() == "X:web:field" and decision.to_mapping()["reason"] == "needed"
    assert decisions_by_key((decision,))[decision.key()] is decision


def test_sessions_roundtrip_and_corruption(tmp_path: Path) -> None:
    session = ImportSession("abc-1", ImportState.ANALYSED, "source", "deadbeef", pending_files=(".env",), pending_decisions=("x",))
    mapping = session.to_mapping(); assert mapping["updated_at"]
    assert ImportSession.from_mapping(mapping).pending_files == (".env",)
    with pytest.raises(ValidationError):
        ImportSession.from_mapping({})
    store = ImportSessionStore(tmp_path)
    store.save(session); assert stat.S_IMODE(store.path("abc-1").stat().st_mode) == 0o600
    assert store.load("abc-1").state is ImportState.ANALYSED
    for invalid in ("", "ABC", "../x", "a_b"):
        with pytest.raises(ValidationError): store.path(invalid)
    with pytest.raises(ValidationError, match="No existe"):
        store.load("missing")
    store.path("bad").write_text("not json")
    with pytest.raises(ValidationError, match="leer"):
        store.load("bad")
    store.path("list").write_text("[]")
    with pytest.raises(ValidationError, match="objeto"):
        store.load("list")
    store.path("link").symlink_to(store.path("abc-1"))
    with pytest.raises(ValidationError, match="No existe"):
        store.load("link")


def test_content_cache_hit_miss_integrity_and_index(tmp_path: Path) -> None:
    cache = ImportCache(tmp_path)
    source = doc(b"abc", source="https://example.test/c")
    assert cache.get(source.source) is None and cache.stats.misses == 1
    cache.put(source); cache.put(source)
    assert cache.stats.writes == 1
    loaded = cache.get(source.source); assert loaded and loaded.content == b"abc" and cache.stats.hits == 1
    index = tmp_path / "sources.json"
    index.write_text(json.dumps({"x": {"sha256": 3, "final_source": "x"}}))
    assert cache.get("x") is None
    index.write_text("[]")
    with pytest.raises(ValidationError, match="objeto"): cache.get("x")
    index.write_text("bad")
    with pytest.raises(ValidationError, match="dañado"): cache.get("x")
    cache = ImportCache(tmp_path / "other"); cache.put(source)
    content_path = cache._content_path(source.sha256); content_path.write_bytes(b"changed")
    with pytest.raises(ValidationError, match="alterado"): cache.get(source.source)
    content_path.unlink(); assert cache.get(source.source) is None


def test_diff_and_backup_strategies() -> None:
    changes = diff_mappings(
        {"services": {"web": {"ports": [80], "privileged": False, "volumes": ["a"]}}, "gone": 1},
        {"services": {"web": {"ports": [81], "privileged": True, "volumes": ["b"], "name": "x"}}},
    )
    risks = {item.risk for item in changes}
    assert {ChangeRisk.NETWORK, ChangeRisk.SECURITY, ChangeRisk.STORAGE, ChangeRisk.NORMAL} <= risks
    assert changes[0].to_mapping()["path"].startswith("$")
    assert diff_mappings([1], [1]) == ()

    raw = b"""services:
  pg: {image: postgres:16}
  mysql: {image: mariadb:11}
  mongo: {image: mongo:7}
  sqlite: {image: example/sqlite:1}
"""
    kinds = {item.kind for item in BackupStrategyRegistry.detect(analyse(raw))}
    assert kinds == {BackupStrategyKind.POSTGRES, BackupStrategyKind.MYSQL, BackupStrategyKind.MONGODB, BackupStrategyKind.SQLITE}
    storage = StorageCandidate("data", "web", "data", "/data", False, "bulk", StoragePreference.NAS, True, "DATA")
    base = analyse(basic_raw())
    with_storage = replace(base, storage=(storage,))
    assert BackupStrategyRegistry.detect(with_storage)[0].kind is BackupStrategyKind.FILESYSTEM
    assert BackupStrategyRegistry.detect(base) == ()
    budget = ImportPerformanceBudget(); assert budget.limit_for(20) == budget.small_seconds and budget.limit_for(21) == budget.large_seconds


def test_analyzer_complex_decisions_and_profiles(tmp_path: Path) -> None:
    raw = b"""name: demo
include: [extra.yaml]
configs: {cfg: {file: ./cfg.yml}}
secrets: {sec: {file: ./secret.txt}}
services:
  web:
    image: nginx:latest
    privileged: true
    devices: [/dev/dri]
    gpus: all
    use_api_socket: true
    network_mode: host
    pid: host
    ipc: host
    volumes_from: [db]
    oom_kill_disable: true
    cap_add: [NET_ADMIN]
    security_opt: [apparmor=unconfined]
    env_file: [.env]
    configs: [cfg]
    secrets: [sec]
    build: .
    ports: [8080:80]
    volumes: [/var/run/docker.sock:/var/run/docker.sock, /tmp/data:/data]
  db:
    image: postgres:16
    profiles: [db]
    volumes: [db:/var/lib/postgresql/data]
volumes: {db: {}}
"""
    path = tmp_path / "compose.yml"; path.write_bytes(raw)
    analysis = analyse(raw, path=path, profiles=frozenset({"db"}))
    codes = {item.code for item in analysis.findings}
    assert {"PRIVILEGED_CONTAINER", "DEVICE_ACCESS", "GPU_ACCESS", "ENGINE_API_ACCESS", "BUILD_CONTEXT", "ENV_FILES", "CUSTOM_NETWORK_MODE", "DOCKER_SOCKET_ACCESS"} <= codes
    assert analysis.environment_files and analysis.associated_files
    assert any(item.resource_class == "database" for item in analysis.storage)
    assert analysis.to_mapping()["profiles"] == ["db"]
    assert analysis.confirmations and not analysis.blockers
    blocked = analyse(b"services: {broken: {environment: {A: B}}}")
    assert blocked.blockers[0].code == "SERVICE_WITHOUT_IMAGE"


def test_wizard_env_risk_associated_manual_and_errors(tmp_path: Path) -> None:
    root = tmp_path / "files"; root.mkdir()
    (root / ".env").write_text("REQUIRED=from-file\nAPP_SECRET=s\n")
    os.chmod(root / ".env", 0o600)
    (root / "config.yml").write_text("x: 1")
    raw = b"""services:
  web:
    image: nginx:1.27
    env_file: [.env]
    cap_add: [NET_ADMIN]
    configs: [cfg]
    environment: {REQUIRED: '${REQUIRED:?x}'}
    ports: ['8080:80']
configs: {cfg: {file: ./config.yml}}
"""
    compose_path = root / "compose.yml"; compose_path.write_bytes(raw)
    analysis = analyse(raw, path=compose_path)
    actions = {"ADDED_CAPABILITIES": DecisionAction.PRESERVE, "SERVICE_CONFIGS": DecisionAction.PROVIDE_FILES, "EXTERNAL_CONFIGS": DecisionAction.PROVIDE_FILES, "ENV_FILES": DecisionAction.PROVIDE_FILES}
    request = fixed_request(str(compose_path), files_dir=root, risk_actions=actions, risk_reasons={"ADDED_CAPABILITIES": "needed"})
    notices: list[str] = []
    answers = ImportWizard(ScriptedPrompt([False]), notify=notices.append).resolve(analysis, request)
    assert answers.environment and answers.variables["REQUIRED"] == "from-file"
    assert answers.associated and answers.associated.files
    assert "ADDED_CAPABILITIES" in answers.accepted_risks
    assert answers.risk_decisions[0].reason in {"", "needed"}

    manual_request = replace(request, risk_actions={key: DecisionAction.MANUAL for key in actions})
    manual = ImportWizard(ScriptedPrompt([]), notify=notices.append).resolve(analysis, manual_request)
    assert not manual.activate
    cancel_request = replace(request, risk_actions={**actions, "ENV_FILES": DecisionAction.CANCEL})
    with pytest.raises(ValidationError, match="cancelada"):
        ImportWizard(ScriptedPrompt([])).resolve(analysis, cancel_request)

    remote = replace(analysis, source=doc(raw, source="https://example.test/c"))
    with pytest.raises(ValidationError, match="carpeta"):
        ImportWizard(ScriptedPrompt([""])).resolve(remote, replace(request, files_dir=None))
    with pytest.raises(ValidationError, match="no puedo continuar"):
        ImportWizard(ScriptedPrompt([])).resolve(analyse(b"services: {x: {}}"), fixed_request("x"))


def test_generator_complex_paths_env_build_and_reports(tmp_path: Path) -> None:
    root = tmp_path / "files"; root.mkdir()
    (root / ".env").write_text("USER_VALUE=from-user\n")
    build = root / "build"; build.mkdir(); (build / "Dockerfile").write_text("FROM nginx:1.27")
    raw = b"""name: demo
services:
  web:
    build: ./build
    image: nginx:latest
    env_file: [.env]
    environment: {USER_VALUE: '${USER_VALUE}', APP_SECRET: literal}
    cap_add: [CHOWN]
    labels: {keep: yes}
    container_name: old
    ports: ['8080:80']
    volumes: [data:/data]
  init:
    image: busybox:1.36
    command: ['true']
volumes: {data: {}}
"""
    path = root / "compose.yml"; path.write_bytes(raw)
    analysis = analyse(raw, path=path)
    env = EnvironmentFileResolver().resolve(analysis.environment_files, root=root)
    associated = AssociatedFileResolver().resolve((AssociatedFileReference("build", AssociatedFileKind.BUILD, "web"),), root=root)
    storage = {item.resource_id: item.recommended for item in analysis.storage}
    decisions = tuple(
        RiskDecision(item.code, item.service, item.field, DecisionAction.PRESERVE if item.field in {"build", "env_file", "cap_add", "labels"} else DecisionAction.REMOVE, item.fingerprint)
        for item in analysis.confirmations
    )
    answers = ImportAnswers("demo", "Demo", "D", "other", "https://e/", AccessMode.NONE, "", 0, storage, {"USER_VALUE": "generated"}, {"web": "1.27"}, frozenset({"ADDED_CAPABILITIES"}), frozenset({"web:80/tcp"}), False, decisions, root, env, associated)
    destination, report = ModuleGenerator(tmp_path / "apps", tmp_path / "cache").generate(analysis, answers)
    compose = yaml.safe_load((destination / "compose.yaml").read_text())
    assert compose["services"]["web"]["env_file"] == ["./env/.env"]
    assert compose["services"]["web"]["build"] == "./external/web-build"
    assert compose["services"]["init"]["restart"] == "no"
    assert (destination / "external/web-build/Dockerfile").is_file()
    assert "NidoOps" in (destination / "README.md").read_text()
    assert (destination / "IMPORT_SNAPSHOT.json").is_file() and report.is_file()
    hook = (destination / "hooks/configure.sh").read_text()
    assert hook.index('env/.env') < hook.index('--input "$generated"')
    assert "APP_SECRET" in (destination / "env.example").read_text()
    assert json.loads((destination / "IMPORT_REPORT.json").read_text())["brand"] == "NidoOps"
    with pytest.raises(ValidationError, match="Ya existe"):
        ModuleGenerator(tmp_path / "apps", tmp_path / "cache").generate(analysis, answers)


def test_service_multi_source_cache_session_refresh_and_failure(tmp_path: Path) -> None:
    base = tmp_path / "base.yml"; override = tmp_path / "override.yml"
    base.write_text("services:\n  web:\n    image: nginx:1.27\n")
    override.write_text("services:\n  web:\n    ports: ['8080:80']\n")
    request = fixed_request(str(base), overrides=(str(override),), session_id="session-1")
    service = ImportComposeService(apps_dir=tmp_path / "apps", cache_dir=tmp_path / "cache")
    reviewed: list[ComposeAnalysis] = []
    result = service.execute(request, prompt=ScriptedPrompt([False]), review=reviewed.append, dry_run=True)
    assert result.status == "analysed" and reviewed[0].ports
    assert service.sessions.load("session-1").state is ImportState.ANALYSED
    resumed = service.execute(replace(request, resume=True), prompt=ScriptedPrompt([False]), dry_run=True)
    assert resumed.session_id == "session-1"
    override.write_text("services:\n  web:\n    ports: ['9090:80']\n")
    with pytest.raises(ValidationError, match="ha cambiado"):
        service.execute(replace(request, resume=True), prompt=ScriptedPrompt([False]), dry_run=True)

    generated = service.execute(replace(request, session_id="session-2", overrides=()), prompt=ScriptedPrompt([False]))
    snapshot = generated.module_path / "IMPORT_SNAPSHOT.json"  # type: ignore[operator]
    assert snapshot.is_file()
    base.write_text("services:\n  web:\n    image: nginx:1.28\n")
    refresh_request = fixed_request(str(base), image_tags={})
    diff_only = service.refresh("demo", refresh_request, prompt=ScriptedPrompt([False]), dry_run=True)
    assert diff_only.changes and diff_only.draft_path is None
    draft = service.refresh("demo", refresh_request, prompt=ScriptedPrompt([False]))
    assert draft.draft_path and draft.draft_path.exists()
    no_change = service.refresh("demo", replace(refresh_request, source=str(base)), prompt=ScriptedPrompt([False]), dry_run=True)
    assert isinstance(no_change.changes, tuple)
    with pytest.raises(ValidationError, match="snapshot"):
        service.refresh("missing", refresh_request, prompt=ScriptedPrompt([]))
    bad_dir = tmp_path / "apps/bad"; bad_dir.mkdir(); (bad_dir / "IMPORT_SNAPSHOT.json").write_text("[]")
    with pytest.raises(ValidationError, match="dañado"):
        service.refresh("bad", refresh_request, prompt=ScriptedPrompt([]))

    failing = fixed_request(str(tmp_path / "missing.yml"), session_id="failure")
    with pytest.raises(ValidationError):
        service.execute(failing, prompt=ScriptedPrompt([]))


def test_cli_request_refresh_and_use_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = argparse.Namespace(
        source="x", import_storage=["data=nas"], import_risk_action=["X=remove"], import_risk_reason=["X=reason"],
        import_app_id="a", import_name="A", import_description="D", import_category="other", import_homepage="https://e/",
        import_access="none", import_proxy_service="", import_proxy_port=0, import_value=["A=1"], import_image_tag=["web=1"],
        import_accept_risk=["X"], import_keep_port=["web:80/tcp"], import_activate=True, import_allow_http=False,
        import_max_bytes=100, import_overrides=["o"], import_profiles=["gpu"], import_files_dir=str(tmp_path), import_session="s",
        import_resume=True, import_refresh=True, import_no_cache=True, refresh_app_id="a",
    )
    request = _request(base)
    assert request.storage["data"] is StoragePreference.NAS and request.risk_actions["X"] is DecisionAction.REMOVE
    bad = argparse.Namespace(**{**vars(base), "import_storage": ["x=bad"]})
    with pytest.raises(ValidationError, match="local o nas"): _request(bad)
    bad = argparse.Namespace(**{**vars(base), "import_risk_action": ["X=bad"]})
    with pytest.raises(ValidationError, match="acción no válida"): _request(bad)

    analysis = analyse(basic_raw())
    refresh_result = SimpleNamespace(changes=(ImportChange("$.x", 1, 2, ChangeRisk.NORMAL),), draft_path=tmp_path / "draft", to_mapping=lambda: {"ok": True})
    class App:
        def refresh(self, *args: object, **kwargs: object) -> object: return refresh_result
    class UI:
        def __init__(self) -> None: self.rows=[]
        def header(self, x: object) -> None: pass
        def info(self, x: object) -> None: pass
        def ok(self, x: object) -> None: pass
        def warning(self, x: object) -> None: pass
        def table(self, h: object, r: object) -> None: self.rows.extend(list(r))
        def json(self, x: object) -> None: self.data=x
    ui=UI(); runtime=SimpleNamespace(ui=ui, context=SimpleNamespace(non_interactive=True, assume_yes=True, dry_run=False, output_json=False, output_json_lines=False), application=SimpleNamespace(import_compose=App()))
    monkeypatch.setattr("homelab.commands.import_compose.default_prompt", lambda **_: ScriptedPrompt([]))
    assert cmd_refresh_compose(runtime, base) == 0 and ui.rows
    runtime.context.output_json=True; assert cmd_refresh_compose(runtime, base) == 0 and ui.data == {"ok": True}
    refresh_result.changes=(); refresh_result.draft_path=None; runtime.context.output_json=False; runtime.context.dry_run=True
    assert cmd_refresh_compose(runtime, base) == 0
    runtime.context.dry_run=False; assert cmd_refresh_compose(runtime, base) == 0

    class Service:
        def refresh(self, *args: object, **kwargs: object) -> object: return refresh_result
    assert ImportComposeUseCase(Service()).refresh("a", fixed_request("x"), prompt=ScriptedPrompt([])) is refresh_result  # type: ignore[arg-type]


def test_env_merge_tool_and_performance(tmp_path: Path) -> None:
    first=tmp_path/"one.env"; second=tmp_path/"two.env"; out=tmp_path/"out.env"
    first.write_text("A=1\nB=old\n"); second.write_text("B=new\nC=3\n")
    subprocess.run([sys.executable, "tools/env_merge.py", "--output", str(out), "--input", str(first), "--input", str(second)], check=True)
    assert out.read_text().splitlines() == ["A=1", "B=new", "C=3"]
    assert stat.S_IMODE(out.stat().st_mode) == 0o600

    services = "\n".join(f"  s{i}: {{image: nginx:1.27}}" for i in range(100))
    raw=("services:\n"+services+"\n").encode()
    start=time.perf_counter(); analyse(raw); elapsed=time.perf_counter()-start
    assert elapsed < ImportPerformanceBudget().large_seconds


def test_architecture_has_no_web_and_brand_aliases() -> None:
    root=Path(__file__).resolve().parents[2]
    pyproject=(root/"pyproject.toml").read_text()
    assert 'nidoops = "homelab.cli:main"' in pyproject
    assert not any(term in pyproject.lower() for term in ("fastapi", "flask", "django"))
    assert (root/"nidoops").is_file() and (root/"homelab").is_file()


def test_remaining_analyzer_associated_shapes(tmp_path: Path) -> None:
    raw = b"""include: [{path: extra.yml}]
configs: {cfg: {file: cfg.yml}, inline: {content: x}}
secrets: {secret: {file: secret.txt}}
services:
  web:
    image: nginx:1
    build: {context: build, dockerfile: Dockerfile}
    label_file: [labels.one, labels.two]
    extends: {file: base.yml, service: base}
"""
    analysis = analyse(raw)
    paths = {item.path for item in analysis.associated_files}
    assert {"extra.yml", "cfg.yml", "secret.txt", "build", "labels.one", "labels.two", "base.yml"} <= paths
    # A supplied fingerprint must be retained instead of recalculated.
    from homelab.importer.analyzer import _decision_finding
    finding = _decision_finding("X", "x", "x", actions=(DecisionAction.REMOVE,), recommended=DecisionAction.REMOVE, fingerprint="fixed")
    assert finding.fingerprint == "fixed"


def test_associated_directory_special_and_total_limits(tmp_path: Path) -> None:
    root = tmp_path / "root"; root.mkdir()
    directory = root / "directory"; directory.mkdir()
    (directory / "a").write_bytes(b"1234")
    with pytest.raises(ValidationError, match="límite"):
        AssociatedFileResolver(maximum_total_bytes=2).resolve((AssociatedFileReference("directory", AssociatedFileKind.BUILD),), root=root)
    if hasattr(os, "mkfifo"):
        fifo = directory / "pipe"; os.mkfifo(fifo)
        with pytest.raises(ValidationError, match="entrada especial"):
            AssociatedFileResolver().resolve((AssociatedFileReference("directory", AssociatedFileKind.BUILD),), root=root)


def test_generator_private_edge_matrix(tmp_path: Path) -> None:
    from homelab.importer.generator import (
        _harden_service, _image_with_tag, _mount_decision, _strip_import_only_fields,
        _transform_mounts, _transform_service,
    )
    analysis = analyse(b"""configs: {cfg: {file: cfg.yml}}
secrets: {sec: {file: sec.txt}}
include: [extra.yml]
services:
  web:
    image: nginx:1
    build: {context: build, dockerfile: Dockerfile}
    label_file: [a.labels, b.labels]
    extends: {file: base.yml, service: base}
    env_file: [{path: app.env, required: false, format: raw}]
    security_opt: [apparmor=test]
    network_mode: host
    volumes: [/tmp/data:/data, /var/run/docker.sock:/var/run/docker.sock, missing:/missing]
""")
    base = ImportAnswers("x", "X", "D", "other", "https://e", AccessMode.NONE, "", 0,
                         {item.resource_id: item.recommended for item in analysis.storage}, {}, {}, frozenset(), frozenset(), False)
    assert _image_with_tag("", "web", base) == ""
    assert _mount_decision("/var/run/docker.sock", base, "web") is DecisionAction.REMOVE
    assert _mount_decision("/tmp/x", base, "web") is DecisionAction.REMAP
    decisions = (
        RiskDecision("BUILD_CONTEXT", "web", "build", DecisionAction.PRESERVE, "x"),
        RiskDecision("LABEL_FILE", "web", "label_file", DecisionAction.PRESERVE, "x"),
        RiskDecision("EXTENDS", "web", "extends", DecisionAction.PRESERVE, "x"),
        RiskDecision("ENV_FILES", "web", "env_file", DecisionAction.PRESERVE, "x"),
        RiskDecision("CUSTOM_SECURITY_OPTIONS", "web", "security_opt", DecisionAction.PRESERVE, "x"),
        RiskDecision("CUSTOM_NETWORK_MODE", "web", "network_mode", DecisionAction.PRESERVE, "x"),
        RiskDecision("ABSOLUTE_HOST_MOUNT", "web", "volumes", DecisionAction.PRESERVE, "x"),
        RiskDecision("DOCKER_SOCKET_ACCESS", "web", "volumes", DecisionAction.PRESERVE, "x"),
        RiskDecision("EXTERNAL_CONFIGS", "", "configs", DecisionAction.PROVIDE_FILES, "x"),
        RiskDecision("EXTERNAL_SECRETS", "", "secrets", DecisionAction.PROVIDE_FILES, "x"),
        RiskDecision("EXTERNAL_INCLUDE", "", "include", DecisionAction.PROVIDE_FILES, "x"),
    )
    answers = replace(base, risk_decisions=decisions)
    service = analysis.compose.service("web").to_mapping()
    _strip_import_only_fields("web", service, answers)
    assert service["build"]["context"] == "./external/web-build"  # type: ignore[index]
    assert service["label_file"] == ["./external/a.labels", "./external/b.labels"]
    assert service["extends"]["file"] == "./external/base.yml"  # type: ignore[index]
    assert service["env_file"][0]["path"] == "./env/app.env"  # type: ignore[index]
    caps: set[str] = set(); secrets: set[str] = set()
    _harden_service(analysis, "web", service, answers, secrets, caps)
    assert "apparmor=test" in service["security_opt"] and service["network_mode"] == "host"
    candidates = {(item.service, item.source, item.target): item for item in analysis.storage}
    _transform_mounts("web", service, candidates, answers)
    assert service["volumes"]
    transformed = _transform_service(analysis, answers, "web", analysis.compose.service("web").raw, candidates, set(), set())
    assert "networks" not in transformed
    broken = {"environment": {}}
    with pytest.raises(ValidationError, match="falta una imagen"):
        _harden_service(analysis, "web", broken, base, set(), set())

    compose, _, _ = ModuleGenerator(tmp_path / "apps", tmp_path / "cache")._transform_compose(analysis, answers)
    assert compose["configs"]["cfg"]["file"] == "./external/cfg.yml"  # type: ignore[index]
    assert compose["secrets"]["sec"]["file"] == "./env/sec.txt"  # type: ignore[index]
    assert compose["include"] == ["./external/extra.yml"]


def test_generator_hook_all_backup_and_variable_paths() -> None:
    raw = b"""services:
  pg: {image: postgres:16, volumes: [pg:/var/lib/postgresql/data]}
  my: {image: mysql:8, volumes: [my:/var/lib/mysql]}
  mongo: {image: mongo:7, volumes: [mo:/data/db]}
  web:
    image: nginx:1
    environment: {PLAIN: '${PLAIN:-x}', APP_SECRET: '${APP_SECRET:?x}', TZ: '${TZ}'}
volumes: {pg: {}, my: {}, mo: {}}
"""
    analysis = analyse(raw)
    storage = {item.resource_id: item.recommended for item in analysis.storage}
    answers = ImportAnswers("a", "A", "D", "other", "https://e", AccessMode.NONE, "", 0, storage, {"PLAIN": 'a"b'}, {}, frozenset(), frozenset(), False)
    configure = ModuleGenerator._configure_hook(analysis, answers, {"APP_SECRET", "PRESENT"})
    assert "hook_secret_get APP_SECRET" in configure and 'PLAIN=$(env_quote "a\\"b")' in configure
    # User .env is merged first; NidoOps generated values win afterwards.
    assert configure.index('env/.env') < configure.index('args+=(--input "$generated")')
    backup = ModuleGenerator._backup_hook(analysis)
    restore = ModuleGenerator._restore_hook(analysis)
    assert "pg_dumpall" in backup and "mysqldump" in backup and "mongodump" in backup
    assert "psql" in restore and "mysql" in restore and "mongorestore" in restore
    no_online = replace(analysis, services=(ServiceSummary("sqlite", "sqlite:1", "database", (), False),))
    assert "bstop" in ModuleGenerator._backup_hook(no_online)


def test_wizard_remaining_env_associated_and_risk_branches(tmp_path: Path) -> None:
    optional_ref = EnvironmentFileReference("optional.env", EnvironmentFileScope.PROJECT, required=False)
    base_analysis = analyse(basic_raw())
    optional = replace(base_analysis, environment_files=(optional_ref,))
    assert ImportWizard(ScriptedPrompt([]))._environment_root(optional, fixed_request("x"), "a") is None
    runtime = tmp_path / "runtime"
    required = replace(base_analysis, environment_files=(EnvironmentFileReference(".env", EnvironmentFileScope.PROJECT),))
    wizard = ImportWizard(ScriptedPrompt([str(tmp_path)]), runtime_apps_dir=runtime)
    assert wizard._environment_root(required, fixed_request("x"), "a") == tmp_path
    local = tmp_path / "compose.yml"; local.write_bytes(basic_raw()); (tmp_path / ".env").write_text("A=1")
    local_analysis = replace(required, source=doc(basic_raw(), local))
    assert ImportWizard(ScriptedPrompt([str(tmp_path)]))._environment_root(local_analysis, fixed_request(str(local)), "a") == tmp_path
    assert ImportWizard._image_is_mutable("") is False

    legacy = ImportFinding("LEGACY", RiskLevel.WARNING, "Legacy", "desc", requires_confirmation=True)
    legacy_analysis = replace(base_analysis, findings=(legacy,))
    accepted, decisions = ImportWizard(ScriptedPrompt([True]))._resolve_risks(legacy_analysis, fixed_request("x"))
    assert "LEGACY" in accepted and decisions[0].action is DecisionAction.PRESERVE
    with pytest.raises(ValidationError, match="cancelada"):
        ImportWizard(ScriptedPrompt([False]))._resolve_risks(legacy_analysis, fixed_request("x"))

    associated = replace(base_analysis, associated_files=(AssociatedFileReference("x", AssociatedFileKind.CONFIG),))
    remove_decision = (RiskDecision("X", "", "configs", DecisionAction.REMOVE, "x"),)
    assert ImportWizard(ScriptedPrompt([]))._resolve_associated(associated, fixed_request("x"), remove_decision, None) is None
    with pytest.raises(ValidationError, match="carpeta"):
        ImportWizard(ScriptedPrompt([""]))._resolve_associated(associated, fixed_request("x"), (), None)


def test_service_remote_cache_waiting_failed_after_load_and_refresh_overwrite(tmp_path: Path) -> None:
    raw = b"services:\n  web:\n    image: nginx:1\n    env_file: [.env]\n"
    source = doc(raw, source="https://example.test/compose.yml")
    class Loader:
        calls = 0
        def load(self, *args: object, **kwargs: object) -> SourceDocument:
            self.calls += 1; return source
    loader = Loader()
    service = ImportComposeService(apps_dir=tmp_path/"apps", cache_dir=tmp_path/"cache", source_loader=loader)  # type: ignore[arg-type]
    request = fixed_request(source.source, files_dir=tmp_path, risk_actions={"ENV_FILES": DecisionAction.REMOVE})
    # Optional/removed env means generation can continue; second analysis is served by cache.
    service.execute(request, prompt=ScriptedPrompt([False]), dry_run=True)
    service.execute(request, prompt=ScriptedPrompt([False]), dry_run=True)
    assert loader.calls == 1 and service.cache.stats.hits == 1
    service.execute(replace(request, refresh=True), prompt=ScriptedPrompt([False]), dry_run=True)
    assert loader.calls == 2
    combined = service._combined_source((source,), parse_compose(raw))
    assert combined.local_path is None

    # Failure after acquisition records FAILED.
    bad = doc(b"services: {broken: {}}", source="https://example.test/bad")
    loader2 = SimpleNamespace(load=lambda *a, **k: bad)
    failing = ImportComposeService(apps_dir=tmp_path/"a2", cache_dir=tmp_path/"c2", source_loader=loader2)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        failing.execute(fixed_request(bad.source, session_id="failed"), prompt=ScriptedPrompt([]))
    assert failing.sessions.load("failed").state is ImportState.FAILED

    # Waiting-for-files state is written before the wizard rejects a missing folder.
    waiting = ImportComposeService(apps_dir=tmp_path/"a3", cache_dir=tmp_path/"c3", source_loader=Loader())  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        waiting.execute(fixed_request(source.source, session_id="waiting", files_dir=None), prompt=ScriptedPrompt(["provide_files", ""]))
    assert waiting.sessions.load("waiting").state is ImportState.WAITING_FOR_FILES


def test_refresh_result_mapping_and_review_branch(tmp_path: Path) -> None:
    analysis = analyse(basic_raw())
    from homelab.importer.models import RefreshComposeResult
    mapping = RefreshComposeResult(analysis, (ImportChange("$.x", 1, 2, ChangeRisk.NORMAL),), tmp_path/"draft", "s").to_mapping()
    assert mapping["draft_path"].endswith("draft") and mapping["changes"]
    assert RefreshComposeResult(analysis, (), None, "s").to_mapping()["draft_path"] is None


def test_review_blocker_warning_line() -> None:
    from homelab.commands.import_compose import _review
    analysis = analyse(b"services: {broken: {}}")
    calls: list[str] = []
    ui = SimpleNamespace(header=lambda x: None, info=lambda x: None, table=lambda h,r: list(r), warning=calls.append, ok=lambda x: None)
    _review(SimpleNamespace(ui=ui), analysis)
    assert calls


def test_last_branch_matrix(tmp_path: Path) -> None:
    # Odd but parseable shapes are ignored safely by associated-file discovery.
    odd = analyse(b"""include: [{other: x}]
services:
  web:
    image: nginx:1
    build: {context: 3}
    label_file: [3]
""")
    assert odd.associated_files == ()

    # Nested directories are part of a build context and contribute to its digest.
    root = tmp_path / "root"; root.mkdir(); build = root / "build"; (build / "nested").mkdir(parents=True)
    (build / "nested/file").write_text("x")
    assert AssociatedFileResolver().resolve((AssociatedFileReference("build", AssociatedFileKind.BUILD),), root=root).files[0].size_bytes == 1
    assert diff_mappings(1, 1) == ()

    # Typed Compose accepts explicit nulls as absent optional values.
    null_service = ComposeServiceSpec.from_mapping("web", {"image": "nginx:1", "profiles": None, "env_file": None})
    assert null_service.profiles == () and null_service.environment_files == ()

    # Compatibility conversion synthesises a raw service from a typed summary.
    summary = ServiceSummary("web", "nginx:1", "web", (), False)
    converted = ComposeAnalysis(doc(b""), "x", (summary,), (), (), (), (), {"services": {}})
    assert converted.compose.service("web").image == "nginx:1"


def test_last_generator_branches(tmp_path: Path) -> None:
    from homelab.importer.generator import _harden_service, _strip_import_only_fields, _transform_mounts
    analysis = analyse(b"services: {web: {image: nginx:1, volumes: [/var/run/docker.sock:/var/run/docker.sock]}}")
    base = ImportAnswers("x", "X", "D", "other", "https://e", AccessMode.NONE, "", 0, {}, {}, {}, frozenset(), frozenset(), False)
    strange = {"image": "nginx:1", "build": ["unexpected"]}
    _strip_import_only_fields("web", strange, replace(base, risk_decisions=(RiskDecision("B", "web", "build", DecisionAction.PRESERVE, "x"),)))
    assert strange["build"] == ["unexpected"]
    build_only = {"build": "."}
    _harden_service(analysis, "web", build_only, base, set(), set())
    assert build_only["init"] is True
    service = {"volumes": ["/var/run/docker.sock:/var/run/docker.sock"]}
    _transform_mounts("web", service, {}, base)
    assert "volumes" not in service

    # Preserve non-mapping project definitions without attempting file rewrites.
    project = ComposeProjectSpec("x", analysis.compose.services, {"services": {"web": {"image": "nginx:1"}}, "configs": "external", "secrets": ["s"]})
    custom = replace(analysis, compose=project)
    decisions = (
        RiskDecision("C", "", "configs", DecisionAction.PRESERVE, "x"),
        RiskDecision("S", "", "secrets", DecisionAction.PRESERVE, "x"),
    )
    transformed, _, _ = ModuleGenerator(tmp_path/"apps", tmp_path/"cache")._transform_compose(custom, replace(base, risk_decisions=decisions))
    assert transformed["configs"] == "external" and transformed["secrets"] == ["s"]

    # Existing secret values in an environment file are never regenerated or echoed.
    env_root = tmp_path / "env"; env_root.mkdir(); (env_root/".env").write_text("APP_SECRET=present\n")
    env_ref = EnvironmentFileReference(".env", EnvironmentFileScope.PROJECT)
    bundle = EnvironmentFileResolver().resolve((env_ref,), root=env_root)
    variable_analysis = replace(analysis, variables=(__import__('homelab.importer', fromlist=['ComposeVariable']).ComposeVariable("APP_SECRET", "", True, True),), environment_files=(env_ref,))
    env_answers = replace(base, environment=bundle)
    hook = ModuleGenerator._configure_hook(variable_analysis, env_answers, {"APP_SECRET"})
    assert "hook_secret_get APP_SECRET" not in hook and "APP_SECRET=$(env_quote" not in hook


def test_last_wizard_and_service_branches(tmp_path: Path) -> None:
    wizard = ImportWizard(ScriptedPrompt([]))
    analysis = analyse(basic_raw())
    assert wizard._environment_root(analysis, fixed_request("x", files_dir=tmp_path), "a") == tmp_path
    # Secrets and defaults do not trigger questions; activation can be preselected.
    from homelab.importer import ComposeVariable
    variable_analysis = replace(analysis, variables=(ComposeVariable("SECRET", "", True, True), ComposeVariable("DEFAULT", "x", False, False)))
    assert wizard._resolve_variables(variable_analysis, fixed_request("x"), None) == {}
    assert wizard._resolve_activation(fixed_request("x", activate=True), ()) is True

    associated = replace(analysis, source=doc(basic_raw(), tmp_path/"compose.yml"), associated_files=(AssociatedFileReference("config.yml", AssociatedFileKind.CONFIG),))
    (tmp_path/"config.yml").write_text("x")
    bundle = wizard._resolve_associated(associated, fixed_request("x"), (), None)
    assert bundle and bundle.files

    # Refresh review callback and replacement of a pre-existing draft directory.
    source = tmp_path/"compose.yml"; source.write_bytes(basic_raw())
    service = ImportComposeService(apps_dir=tmp_path/"apps", cache_dir=tmp_path/"cache")
    generated = service.execute(fixed_request(str(source)), prompt=ScriptedPrompt([False]))
    source.write_text("services:\n  web:\n    image: nginx:1.28\n")
    reviews: list[ComposeAnalysis] = []
    request = fixed_request(str(source))
    first = service.refresh("demo", request, prompt=ScriptedPrompt([False]), review=reviews.append)
    assert first.draft_path and reviews
    # Recreate the same draft path with junk to exercise safe replacement.
    (first.draft_path/"junk").write_text("x")
    second = service.refresh("demo", request, prompt=ScriptedPrompt([False]))
    assert second.draft_path and not (second.draft_path/"junk").exists()


def test_absolute_last_coverage_branches(tmp_path: Path) -> None:
    # Compatibility dict with an already populated services mapping.
    existing = ComposeAnalysis(doc(b""), "x", (), (), (), (), (), {"services": {"web": {"image": "nginx:1"}}})
    assert existing.compose.service("web").image == "nginx:1"

    # Loading without cache must not write an entry.
    source_path = tmp_path / "compose.yml"; source_path.write_bytes(basic_raw())
    service = ImportComposeService(apps_dir=tmp_path/"apps", cache_dir=tmp_path/"cache")
    loaded = service._load_source(str(source_path), fixed_request(str(source_path), use_cache=False))
    assert loaded.content == basic_raw() and service.cache.stats.writes == 0

    # A non-file config definition is preserved without attempting a path rewrite.
    analysis = analyse(basic_raw())
    project = ComposeProjectSpec("x", analysis.compose.services, {"services": {"web": {"image": "nginx:1"}}, "configs": {"inline": "value", "cfg": {"file": "cfg.yml"}}})
    answers = ImportAnswers("x", "X", "D", "other", "https://e", AccessMode.NONE, "", 0, {}, {}, {}, frozenset(), frozenset(), False,
                            (RiskDecision("C", "", "configs", DecisionAction.PRESERVE, "x"),))
    transformed, _, _ = ModuleGenerator(tmp_path/"a", tmp_path/"c")._transform_compose(replace(analysis, compose=project), answers)
    assert transformed["configs"]["inline"] == "value"  # type: ignore[index]

    # Wizard warns about secret files with broad permissions.
    env_root = tmp_path / "env"; env_root.mkdir(); (env_root/".env").write_text("APP_SECRET=x\n"); os.chmod(env_root/".env", 0o644)
    env_ref = EnvironmentFileReference(".env", EnvironmentFileScope.PROJECT)
    env_analysis = replace(analysis, environment_files=(env_ref,))
    notices: list[str] = []
    ImportWizard(ScriptedPrompt([]), notify=notices.append)._resolve_environment(env_analysis, fixed_request("x", files_dir=env_root), "x")
    assert any("permisos" in item for item in notices)

    # Associated file directory can be supplied interactively.
    (tmp_path/"config.yml").write_text("x")
    associated = replace(analysis, associated_files=(AssociatedFileReference("config.yml", AssociatedFileKind.CONFIG),))
    bundle = ImportWizard(ScriptedPrompt([str(tmp_path)]))._resolve_associated(associated, fixed_request("x"), (), None)
    assert bundle and bundle.files


def test_associated_copy_rejects_collisions_changes_and_existing_targets(tmp_path: Path) -> None:
    first = tmp_path / "first"; second = tmp_path / "second"
    first.mkdir(); second.mkdir()
    (first / "same.yml").write_text("one")
    (second / "same.yml").write_text("two")
    one = AssociatedFileResolver().resolve(
        (AssociatedFileReference("same.yml", AssociatedFileKind.CONFIG),), root=first
    ).files[0]
    two = AssociatedFileResolver().resolve(
        (AssociatedFileReference("same.yml", AssociatedFileKind.LABEL),), root=second
    ).files[0]
    from homelab.importer.associated_files import AssociatedFileBundle
    bundle = AssociatedFileBundle((one, two))
    with pytest.raises(ValidationError, match="mismo destino"):
        bundle.copy_public(tmp_path / "out")

    single = AssociatedFileBundle((one,))
    (first / "same.yml").write_text("changed")
    with pytest.raises(ValidationError, match="cambió"):
        single.copy_public(tmp_path / "changed-out")
    assert not (tmp_path / "changed-out" / "same.yml").exists()

    fresh = AssociatedFileResolver().resolve(
        (AssociatedFileReference("same.yml", AssociatedFileKind.CONFIG),), root=first
    )
    target = tmp_path / "existing"; target.mkdir(); (target / "same.yml").write_text("occupied")
    with pytest.raises(ValidationError, match="Ya existe"):
        fresh.copy_public(target)


def test_secret_associated_files_are_required_at_runtime(tmp_path: Path) -> None:
    root = tmp_path / "files"; root.mkdir(); (root / "secret.txt").write_text("secret")
    reference = AssociatedFileReference("secret.txt", AssociatedFileKind.SECRET, "web")
    associated = AssociatedFileResolver().resolve((reference,), root=root)
    analysis = replace(analyse(basic_raw()), associated_files=(reference,))
    answers = ImportAnswers(
        "demo", "Demo", "D", "other", "https://e", AccessMode.NONE, "", 0,
        {}, {}, {}, frozenset(), frozenset(), False, associated=associated,
    )
    hook = ModuleGenerator._configure_hook(analysis, answers, set())
    assert 'APP_DIR/env/secret.txt' in hook
    out = tmp_path / "public"
    associated.copy_public(out)
    assert list(out.iterdir()) == []


def test_session_waiting_decisions_cancelled_and_risk_reuse(tmp_path: Path) -> None:
    raw = b"services:\n  web:\n    image: nginx:1.27\n    privileged: true\n"
    remote = doc(raw, source="https://example.test/risky.yml")
    loader = SimpleNamespace(load=lambda *a, **k: remote)
    service = ImportComposeService(
        apps_dir=tmp_path / "apps", cache_dir=tmp_path / "cache", source_loader=loader
    )  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="cancelada"):
        service.execute(
            fixed_request(remote.source, session_id="cancelled"),
            prompt=ScriptedPrompt(["cancel"]),
        )
    assert service.sessions.load("cancelled").state is ImportState.CANCELLED

    analysis = analyse(raw)
    finding = analysis.confirmations[0]
    previous = {
        "decisions": [
            RiskDecision(
                finding.code, finding.service, finding.field,
                DecisionAction.PRESERVE, finding.fingerprint, "Necesario para esta aplicación",
            ).to_mapping(),
            {"code": "BROKEN", "action": "invalid"},
            {"code": finding.code, "service": finding.service, "field": finding.field,
             "action": "cancel", "fingerprint": finding.fingerprint},
        ]
    }
    actions, reasons = service._reused_risk_inputs(previous, analysis)
    assert actions[finding.key()] is DecisionAction.PRESERVE
    assert reasons[finding.key()] == "Necesario para esta aplicación"
    changed = analyse(raw.replace(b"true", b"false"))
    assert service._reused_risk_inputs(previous, changed) == ({}, {})
    assert service._reused_risk_inputs({"decisions": "bad"}, analysis) == ({}, {})


def test_refresh_reuses_only_unchanged_risk_decisions(tmp_path: Path) -> None:
    source = tmp_path / "compose.yml"
    source.write_text("services:\n  web:\n    image: nginx:1.27\n    cap_add: [CHOWN]\n")
    service = ImportComposeService(apps_dir=tmp_path / "apps", cache_dir=tmp_path / "cache")
    first_request = fixed_request(
        str(source),
        risk_actions={"ADDED_CAPABILITIES": DecisionAction.PRESERVE},
        risk_reasons={"ADDED_CAPABILITIES": "La aplicación lo necesita"},
    )
    service.execute(first_request, prompt=ScriptedPrompt([False]))
    source.write_text("services:\n  web:\n    image: nginx:1.28\n    cap_add: [CHOWN]\n")
    prompt = ScriptedPrompt([False])
    refreshed = service.refresh("demo", fixed_request(str(source)), prompt=prompt)
    assert refreshed.draft_path
    assert not any("capacidad" in question.lower() for question in prompt.questions)


def test_final_integrity_cleanup_and_reuse_edge_branches(tmp_path: Path) -> None:
    from homelab.importer.associated_files import AssociatedFileBundle, _hash_directory, _hash_file

    with pytest.raises(ValidationError, match="archivo regular"):
        _hash_file(tmp_path)
    plain = tmp_path / "plain"; plain.write_text("x")
    with pytest.raises(ValidationError, match="directorio normal"):
        _hash_directory(plain)

    root = tmp_path / "root"; root.mkdir(); directory = root / "build"; directory.mkdir()
    (directory / "Dockerfile").write_text("FROM scratch")
    snapshot = AssociatedFileResolver().resolve(
        (AssociatedFileReference("build", AssociatedFileKind.BUILD, "web"),), root=root
    ).files[0]
    (directory / "Dockerfile").write_text("FROM busybox")
    with pytest.raises(ValidationError, match="cambió"):
        AssociatedFileBundle((snapshot,)).copy_public(tmp_path / "copied")
    assert not (tmp_path / "copied" / "web-build").exists()

    analysis = analyse(b"services:\n  web:\n    image: nginx:1\n    privileged: true\n")
    finding = analysis.confirmations[0]
    previous = {
        "decisions": [
            "not-an-object",
            {"code": finding.code, "service": finding.service, "field": finding.field,
             "action": "preserve", "fingerprint": "different"},
            {"code": finding.code, "service": finding.service, "field": finding.field,
             "action": "preserve", "fingerprint": finding.fingerprint},
        ]
    }
    actions, reasons = ImportComposeService._reused_risk_inputs(previous, analysis)
    assert actions == {finding.key(): DecisionAction.PRESERVE} and reasons == {}


def test_execute_handles_unreadable_session_during_error(tmp_path: Path) -> None:
    raw = b"services: {broken: {}}"
    source = doc(raw, source="https://example.test/broken.yml")
    loader = SimpleNamespace(load=lambda *a, **k: source)
    service = ImportComposeService(
        apps_dir=tmp_path / "apps", cache_dir=tmp_path / "cache", source_loader=loader
    )  # type: ignore[arg-type]
    saved: list[ImportSession] = []

    class BrokenStore:
        def save(self, session: ImportSession) -> None:
            saved.append(session)
        def load(self, session_id: str) -> ImportSession:
            raise ValidationError("unreadable")

    service.sessions = BrokenStore()  # type: ignore[assignment]
    with pytest.raises(ValidationError):
        service.execute(fixed_request(source.source, session_id="broken"), prompt=ScriptedPrompt([]))
    assert saved[-1].state is ImportState.FAILED
