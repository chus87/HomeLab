from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from homelab.command_registry import CommandCategory, CommandSpec, render_command_reference
from homelab.config import default_config
from homelab.db.migrations import m0002_hardening, m0003_operation_history
from homelab.errors import BackupError, CommandError, HealthcheckError
from homelab.integrations.dto import (
    GitHubRelease,
    NpmProxyHost,
    require_object_list,
)
from homelab.integrations.http import HttpClient
from homelab.integrations.npm import NpmClient
from homelab.models.configuration import MigrationSettings, settings_from_json
from homelab.operations.backup_integrity import regular_backup_files
from homelab.operations.backup_retention import _managed_backup
from homelab.operations.health import HealthChecker
from homelab.runner import CommandResult
from homelab.self_runtime import RuntimeManager
from homelab.services.docker import DockerService
from homelab.use_cases.plan import load_saved_plan


def test_registry_documentation_all_argument_kinds() -> None:
    def configure(parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action")
        sub.add_parser("run")
        parser.add_argument("target")
        parser.add_argument("--mode", choices=("a", "b"), default="a")
    spec = CommandSpec(
        "demo", "Demo", CommandCategory.DEVELOPMENT, configure,
        aliases=("d",), examples=("homelab demo run x",), destructive=True, requires_root=True,
    )
    text = render_command_reference((spec,))
    assert "Subcomandos" in text and "`target`" in text and "valores" in text
    assert "Alias: `d`" in text and "Ejemplos" in text


def test_dto_invalid_types_and_empty_domains() -> None:
    with pytest.raises(CommandError, match="lista JSON"):
        require_object_list({}, context="x")
    with pytest.raises(CommandError, match="elemento 0"):
        require_object_list([1], context="x")
    with pytest.raises(CommandError, match="booleano"):
        GitHubRelease.from_mapping({"tag_name":"v1","draft":1,"prerelease":False})
    with pytest.raises(CommandError, match="entero"):
        NpmProxyHost.from_mapping({"id":True,"domain_names":["a.test"]})
    with pytest.raises(CommandError, match="entero"):
        NpmProxyHost.from_mapping({"id":"bad","domain_names":["a.test"]})
    with pytest.raises(CommandError, match="sin dominio"):
        NpmProxyHost.from_mapping({"id":1,"domain_names":[" "]})


def test_http_retries_retry_after_and_exhaustion(monkeypatch) -> None:
    client = HttpClient(base_url="https://example.test")
    sleeps=[]; monkeypatch.setattr("homelab.integrations.http.time.sleep", lambda value:sleeps.append(value))
    outcomes=iter([httpx.ConnectError("down"), SimpleNamespace(status_code=200,headers={},text="ok")])
    def request_outcome(*_args, **_kwargs):
        outcome = next(outcomes)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome
    client.client=SimpleNamespace(request=request_outcome, close=lambda:None)
    assert client.request("GET","/",retries=1).status_code==200 and sleeps

    outcomes=iter([
        SimpleNamespace(status_code=429,headers={"Retry-After":"2"},text="busy"),
        SimpleNamespace(status_code=500,headers={},text="bad"),
        SimpleNamespace(status_code=200,headers={},text="ok"),
    ])
    client.client=SimpleNamespace(request=lambda *_a,**_k: next(outcomes), close=lambda:None)
    assert client.request("GET","/",retries=2).status_code==200
    assert 2.0 in sleeps



def test_health_timeout_after_hook_error(monkeypatch, tmp_path: Path) -> None:
    times=iter([0.0,0.1,0.2,2.0,2.1])
    monkeypatch.setattr("homelab.operations.health.time.monotonic",lambda:next(times))
    monkeypatch.setattr("homelab.operations.health.time.sleep",lambda _v:None)
    records=[]
    checker=HealthChecker(
        SimpleNamespace(get=lambda _a:SimpleNamespace(health=SimpleNamespace(strategy="hook",timeout=1))),
        SimpleNamespace(),
        SimpleNamespace(run=lambda *_a,**_k: (_ for _ in ()).throw(OSError("hook"))),
        SimpleNamespace(record_health=lambda *args:records.append(args)),
        {},
    )
    with pytest.raises(HealthcheckError,match="hook"):
        checker.wait("a",tmp_path,"1",{})
    assert records[-1][2]=="unhealthy"


def test_runtime_manager_symlink_release_and_target(monkeypatch,tmp_path:Path) -> None:
    source=tmp_path/"source"; source.mkdir(); (source/"VERSION").write_text("1")
    context=SimpleNamespace(source_root=source)
    runner=SimpleNamespace(run=lambda *_a,**_k:CommandResult((),0,"","",0))
    base=tmp_path/"opt"/"runtime"; binary=tmp_path/"usr"/"bin"/"homelab"
    releases=base/"releases"; releases.mkdir(parents=True)
    link_target=tmp_path/"real"; link_target.mkdir()
    releases.rmdir(); releases.symlink_to(link_target,target_is_directory=True)
    with pytest.raises(CommandError,match="releases"):
        RuntimeManager(context,runner,base=base,binary=binary)
    releases.unlink(); releases.mkdir()
    manager=RuntimeManager(context,runner,base=base,binary=binary)
    target=releases/manager.release_id(); target.symlink_to(link_target,target_is_directory=True)
    with pytest.raises(CommandError,match="destino"):
        manager.install()


def test_docker_unlocked_malformed_network_and_digest(monkeypatch,tmp_path:Path) -> None:
    service=DockerService(SimpleNamespace())
    calls=[]
    service.run=lambda args,**kwargs: calls.append((args,kwargs)) or CommandResult(tuple(args),0,"","",0)  # type: ignore[method-assign]
    service.compose_unlocked(tmp_path,["config"])
    assert "compose.lock.yaml" not in calls[-1][0]

    service.run=lambda *_a,**_k:CommandResult((),0,'[{"IPAM":{}}]',"",0)  # type: ignore[method-assign]
    service.ensure_network("n","10.0.0.0/24")
    service.run=lambda *_a,**_k:CommandResult((),0,'{}|sha',"",0)  # type: ignore[method-assign]
    record=service.image_record_model("ubuntu:latest")
    assert record.resolved=="ubuntu:latest"


def test_empty_migration_loops_and_model_migration(tmp_path: Path) -> None:
    connection=sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE operations(owner_pid INTEGER, boot_id TEXT, hostname TEXT, heartbeat_at TEXT, plan_json TEXT, preconditions_json TEXT, parent_operation_id TEXT, retry_of TEXT, status TEXT, command TEXT, started_at TEXT)")
    m0002_hardening.apply(connection); m0003_operation_history.apply(connection)
    connection.close()
    raw=default_config("u",tmp_path); raw["migration"]={}
    typed=settings_from_json(raw)
    assert typed.migration==MigrationSettings()
    assert "migration" not in typed.to_mapping()


def test_backup_special_directory_and_disappearing_retention(monkeypatch,tmp_path:Path) -> None:
    root=tmp_path/"backup"; root.mkdir(); child=root/"dir"; child.mkdir()
    original=Path.lstat
    def fake_lstat(self):
        if self==child: return SimpleNamespace(st_mode=0)
        return original(self)
    monkeypatch.setattr(Path,"lstat",fake_lstat)
    with pytest.raises(BackupError,match="entrada especial"):
        regular_backup_files(root)

    item=tmp_path/"2026-01-01_00-00-00-abcdef12"; item.mkdir()
    calls = 0
    def disappearing_lstat(self):
        nonlocal calls
        if self == item:
            calls += 1
            if calls > 1:
                raise FileNotFoundError()
        return original(self)
    monkeypatch.setattr(Path,"lstat",disappearing_lstat)
    assert _managed_backup(tmp_path,item) is None


def test_npm_constructor_and_plan_valid_return(tmp_path:Path) -> None:
    client=NpmClient(); assert client.token==""; client.http=SimpleNamespace(close=lambda:None); client.close()
    schema=tmp_path/"schema.json"; schema.write_text(json.dumps({"type":"object"}))
    plan=tmp_path/"plan.json"
    plan.write_text(json.dumps({
        "applications":[{"id":"a","name":"A","action":"install","target_version":"1","dependencies":[],"storage":[],"domain":None}],
        "generated_at":"now","preconditions":{"config_sha256":"c","lock_sha256":"l","catalog_sha256":"k","state_sha256":"s"}
    }))
    assert load_saved_plan(plan,schema).applications[0].app_id=="a"
