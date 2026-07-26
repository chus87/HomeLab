from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.catalog import loader
from homelab.errors import ValidationError
from homelab.models import CapabilitiesDefinition

ROOT = Path(__file__).resolve().parents[2]


def assert_invalid(call, text: str = "") -> None:
    with pytest.raises(ValidationError, match=text or None):
        call()


def test_json_helpers_and_checksum(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    assert_invalid(lambda: loader._load_json(missing), "JSON inválido")
    bad = tmp_path / "bad.json"; bad.write_text("{")
    assert_invalid(lambda: loader._load_json(bad), "JSON inválido")
    sequence = tmp_path / "sequence.json"; sequence.write_text("[]")
    assert_invalid(lambda: loader._load_json(sequence), "objeto JSON")
    assert_invalid(lambda: loader._object({1: "x"}, label="x"), "objeto JSON")
    assert_invalid(lambda: loader._objects({}, label="x"), "lista")
    assert_invalid(lambda: loader._objects([1], label="x"), "objeto JSON")
    assert_invalid(lambda: loader._strings(["x", 1], label="x"), "lista de texto")

    module = tmp_path / "module"; (module / "hooks").mkdir(parents=True); (module / "migrations").mkdir()
    (module / "app.json").write_text("{}")
    (module / "README.md").write_text("ignored")
    (module / "hooks" / "configure.sh").write_text("one")
    (module / "migrations" / "001.sql").write_text("two")
    first = loader.module_checksum(module)
    (module / "README.md").write_text("changed")
    assert loader.module_checksum(module) == first
    (module / "hooks" / "configure.sh").write_text("changed")
    assert loader.module_checksum(module) != first


def test_storage_validation_matrix() -> None:
    def storage(item): return loader._storage({"storage": [item]}, "app")
    base = {"id": "data", "local": "data", "nas": "data", "write_ids": [], "fallback_mode": "0750"}
    assert storage(base)[0].fallback_mode == 0o750
    for bad in (
        {**base, "id": "BAD"},
        {**base, "local": "/absolute"},
        {**base, "nas": "../escape"},
        {**base, "network_allowed": "yes"},
        {**base, "class": "database", "network_allowed": True},
        {**base, "preferred": "cloud"},
    ):
        assert_invalid(lambda bad=bad: storage(bad))
    assert_invalid(lambda: loader._storage({"storage": [base, base]}, "app"), "duplicado")
    for identity in (
        {"uid": True, "gid": 1}, {"uid": 1, "gid": False}, {"uid": -1, "gid": 1},
        {"uid": 1, "gid": 2**31}, {"uid": "1", "gid": 1},
    ):
        assert_invalid(lambda identity=identity: storage({**base, "write_ids": [identity]}), "UID/GID")
    assert storage({**base, "write_ids": [{"uid": 1000, "gid": 1001}]})[0].write_ids == ((1000, 1001),)
    assert_invalid(lambda: storage({**base, "fallback_mode": 750}), "fallback_mode")
    assert_invalid(lambda: storage({**base, "fallback_mode": "bad"}), "fallback_mode")


def valid_versions() -> dict:
    return {
        "schema_version": 1,
        "recommended": "1.0",
        "provider": {"type": "static", "include_prereleases": False},
        "normalization": {},
        "compatibility": {"notes": []},
        "latest_requires_confirmation": True,
        "images": [{"name": "app", "reference": "repo:{version}", "versioned": True}],
    }


def test_versions_validation_matrix() -> None:
    assert loader._versions(valid_versions(), "app").recommended == "1.0"
    invalids = []
    invalids.append({**valid_versions(), "schema_version": 2})
    for image in (
        {"reference": "repo:{version}", "versioned": "yes"},
        {"reference": "", "versioned": False},
        {"reference": "repo:fixed", "versioned": True},
        {"reference": "repo:latest", "versioned": False},
    ):
        value = valid_versions(); value["images"] = [image]; invalids.append(value)
    value = valid_versions(); value["provider"] = {"include_prereleases": "yes"}; invalids.append(value)
    value = valid_versions(); value["latest_requires_confirmation"] = "yes"; invalids.append(value)
    for value in invalids:
        assert_invalid(lambda value=value: loader._versions(value, "app"))


def test_manifest_component_validation_matrix(tmp_path: Path) -> None:
    app = "app"
    assert loader._dependencies({}, app) == ((), ())
    assert_invalid(lambda: loader._boolean({"x": 1}, "x", label="l"), "booleano")
    assert loader._boolean({}, "x", label="l", default=True) is True
    assert_invalid(lambda: loader._capabilities({"capabilities": {"unknown": True}}, app), "desconocidas")
    assert_invalid(lambda: loader._capabilities({"capabilities": {"proxy": "yes"}}, app), "booleano")

    assert_invalid(lambda: loader._security({"security": {"privileged": "always"}}, app), "privileged")
    assert_invalid(lambda: loader._security({"security": {"optional_features": ["x", "x"]}}, app), "duplicados")
    security = loader._security({}, app)
    assert security.no_new_privileges is True

    def ports(items): return loader._host_ports({"host_ports": items}, app)
    for item in (
        {"protocol": "sctp", "scope": "lan", "port": 80},
        {"protocol": "tcp", "scope": "world", "port": 80},
        {"protocol": "tcp", "scope": "lan", "port": True},
        {"protocol": "tcp", "scope": "lan", "port": 0},
    ):
        assert_invalid(lambda item=item: ports([item]))
    assert_invalid(lambda: ports([{"port": 80}, {"port": 80}]), "duplicado")
    assert ports([{"protocol": "udp", "scope": "public", "port": 53}])[0].protocol == "udp"

    assert_invalid(lambda: loader._backup({"backup": {"consistency": "live"}}, app), "consistency")
    assert_invalid(lambda: loader._restore({"restore": {"documentation": 1}}, app), "texto")
    assert_invalid(lambda: loader._health({"health": {"strategy": "http"}}, app), "strategy")
    for timeout in (True, 0, "1"):
        assert_invalid(lambda timeout=timeout: loader._health({"health": {"timeout": timeout}}, app), "timeout")
    assert_invalid(lambda: loader._access({"access": {"protocol": ""}}, app), "protocol")
    for port in (True, 0, 70000, "80"):
        assert_invalid(lambda port=port: loader._access({"access": {"direct_port": port}}, app), "direct_port")

    assert_invalid(lambda: loader._credentials({"credentials": {"mode": "manual"}}, app), "mode")
    assert_invalid(lambda: loader._credentials({"credentials": {"onboarding_note": 1}}, app), "onboarding_note")
    for field in (
        {"source": "other", "key": "X"},
        {"source": "literal", "key": 1},
        {"source": "literal", "key": ""},
    ):
        assert_invalid(lambda field=field: loader._credentials({"credentials": {"fields": [field]}}, app))
    credentials = loader._credentials({"credentials": {"mode": "generated", "fields": [{"source": "secret", "key": "PASSWORD"}]}}, app)
    assert credentials.fields[0].label == "Dato"

    caps = CapabilitiesDefinition(False, False, False, False, False)
    for proxy in (
        {"enabled": "yes"}, {"websocket": "yes"}, {"port": True}, {"port": -1},
        {"default_access": "world"},
    ):
        assert_invalid(lambda proxy=proxy: loader._proxy({"proxy": proxy}, caps, app))
    assert_invalid(lambda: loader._proxy({"proxy": {"enabled": True}}, caps, app), "no coincide")
    assert loader._proxy({}, caps, app).enabled is False

    module = tmp_path / "module"; module.mkdir()
    executable = module / "configure.sh"; executable.write_text("#!/bin/sh\n"); executable.chmod(0o755)
    assert_invalid(lambda: loader._hooks({"hooks": {"unknown": "configure.sh"}}, module, app), "desconocido")
    assert_invalid(lambda: loader._hooks({"hooks": {"configure": 1}}, module, app), "ruta")
    assert_invalid(lambda: loader._hooks({"hooks": {"configure": "missing.sh"}}, module, app), "falta")
    executable.chmod(0o644)
    assert_invalid(lambda: loader._hooks({"hooks": {"configure": "configure.sh"}}, module, app), "ejecutable")
    executable.chmod(0o755)
    hooks = loader._hooks({"hooks": {"configure": "configure.sh"}}, module, app)
    assert hooks["configure"] == executable
    assert_invalid(lambda: loader._hooks({"hooks": {}}, module, app), "obligatorio")
    assert_invalid(lambda: loader._validate_operation_hooks({"backup": {"supported": True}}, hooks, app), "backup")
    assert_invalid(lambda: loader._validate_operation_hooks({"restore": {"supported": True}}, hooks, app), "restore")


def test_required_files_and_load_module_validation(tmp_path: Path) -> None:
    incomplete = tmp_path / "demo"; incomplete.mkdir()
    assert_invalid(lambda: loader._required_files(incomplete), "incompleto")

    module = tmp_path / "omnitools"
    shutil.copytree(ROOT / "apps" / "omnitools", module)
    loaded = loader.load_module(module)
    assert loaded.id == "omnitools"


def test_load_module_id_schema_and_capability_consistency(tmp_path: Path) -> None:
    source = ROOT / "apps" / "omnitools"
    target = tmp_path / "omnitools"
    shutil.copytree(source, target)

    manifest_path = target / "app.json"
    original = json.loads(manifest_path.read_text())
    manifest = dict(original); manifest["id"] = "other"
    manifest_path.write_text(json.dumps(manifest))
    assert_invalid(lambda: loader.load_module(target), "no coincide")

    manifest = dict(original); manifest["schema_version"] = 99
    manifest_path.write_text(json.dumps(manifest))
    assert_invalid(lambda: loader.load_module(target), "schema_version")

    manifest = json.loads(json.dumps(original)); manifest["capabilities"]["backup"] = not manifest["backup"]["supported"]
    manifest_path.write_text(json.dumps(manifest))
    assert_invalid(lambda: loader.load_module(target), "capabilities.backup")

    manifest = json.loads(json.dumps(original)); manifest["capabilities"]["restore"] = not manifest["restore"]["supported"]
    manifest_path.write_text(json.dumps(manifest))
    assert_invalid(lambda: loader.load_module(target), "capabilities.restore")


def module_stub(app_id: str, *, deps=(), optional=(), status="active", order=1):
    return SimpleNamespace(
        id=app_id, name=app_id.title(), required_dependencies=tuple(deps),
        optional_dependencies=tuple(optional), status=status, order=order,
    )


def test_catalog_load_dependencies_lookup_closure_and_cycles(tmp_path: Path, monkeypatch) -> None:
    apps = tmp_path / "apps"; (apps / "a").mkdir(parents=True); (apps / "b").mkdir()
    (apps / "a" / "app.json").write_text("{}")
    (apps / "b" / "app.json").write_text("{}")
    monkeypatch.setattr(loader, "load_module", lambda path: module_stub("same"))
    assert_invalid(lambda: loader.Catalog(apps).load(), "duplicado")

    catalog = loader.Catalog(apps)
    catalog.modules = {"a": module_stub("a", deps=("missing",))}
    assert_invalid(catalog.validate_dependencies, "inexistente")
    catalog.modules = {"a": module_stub("a", optional=("missing",))}
    assert_invalid(catalog.validate_dependencies, "inexistente")

    catalog.modules = {
        "a": module_stub("a", deps=("b",), order=2),
        "b": module_stub("b", order=1),
        "draft": module_stub("draft", status="draft"),
    }
    assert set(catalog.active()) == {"a", "b"}
    assert catalog.get("b").id == "b"
    assert_invalid(lambda: catalog.get("missing"), "desconocida")
    assert catalog.closure(["a"]) == {"a", "b"}
    assert catalog.topological_order(["a"]) == ["b", "a"]
    catalog.validate_dependencies()

    catalog.modules = {
        "a": module_stub("a", deps=("b",)),
        "b": module_stub("b", deps=("a",)),
    }
    assert_invalid(lambda: catalog.topological_order(["a"]), "Ciclo")


def test_topological_order_multiple_and_duplicate_dependencies(tmp_path: Path) -> None:
    catalog = loader.Catalog(tmp_path)
    catalog.modules = {
        "a": module_stub("a", order=1),
        "b": module_stub("b", order=2),
        "c": module_stub("c", deps=("a", "b", "a"), order=3),
    }
    assert catalog.topological_order(["c"]) == ["a", "b", "c"]
