from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from homelab.catalog import Catalog
from homelab.config import default_config, validate_config
from homelab.context import AppContext
from homelab.errors import ValidationError
from homelab.operations.hooks import HookExecutor
from homelab.runner import CommandRunner
from homelab.services.docker import DockerService

ROOT = Path(__file__).resolve().parents[2]


def _networks(service: dict[str, object]) -> set[str]:
    value = service.get("networks", [])
    if isinstance(value, list):
        return {str(item) for item in value}
    if isinstance(value, dict):
        return {str(item) for item in value}
    return set()


def test_every_active_service_uses_common_runtime_hardening() -> None:
    catalog = Catalog(ROOT / "apps").load()
    for app_id, module in catalog.active().items():
        compose = yaml.safe_load(module.compose_file.read_text(encoding="utf-8"))
        for service_name, service in compose["services"].items():
            assert service.get("init") is True, f"{app_id}/{service_name}"
            assert "no-new-privileges:true" in service.get("security_opt", []), f"{app_id}/{service_name}"
            assert "mem_limit" in service, f"{app_id}/{service_name}"
            assert "pids_limit" in service, f"{app_id}/{service_name}"
            assert service.get("privileged") is not True, f"{app_id}/{service_name}"


def test_internal_datastores_are_only_attached_to_internal_networks() -> None:
    catalog = Catalog(ROOT / "apps").load()
    for app_id, module in catalog.active().items():
        compose = yaml.safe_load(module.compose_file.read_text(encoding="utf-8"))
        networks = compose.get("networks", {})
        for service_name in ("database", "redis"):
            service = compose["services"].get(service_name)
            if not isinstance(service, dict):
                continue
            for network in _networks(service):
                assert networks[network].get("internal") is True, f"{app_id}/{service_name}/{network}"


def test_immich_machine_learning_has_explicit_egress_without_exposing_datastores() -> None:
    compose = yaml.safe_load((ROOT / "apps/immich/compose.yaml").read_text(encoding="utf-8"))
    assert _networks(compose["services"]["database"]) == {"backend"}
    assert _networks(compose["services"]["redis"]) == {"backend"}
    assert _networks(compose["services"]["immich-machine-learning"]) == {"backend", "egress"}
    assert compose["networks"]["backend"]["internal"] is True
    assert compose["networks"]["egress"].get("internal") is not True


def test_npm_admin_panel_is_not_exposed_on_all_interfaces_by_default() -> None:
    raw = (ROOT / "apps/nginx-proxy-manager/compose.yaml").read_text(encoding="utf-8")
    configure = (ROOT / "apps/nginx-proxy-manager/hooks/configure.sh").read_text(encoding="utf-8")
    assert "NPM_ADMIN_BIND_IP:-127.0.0.1" in raw
    assert "HOMELAB_SERVER_IP:-127.0.0.1" in configure
    assert "NPM_ADMIN_BIND_IP:-0.0.0.0" not in raw


def test_privileged_and_net_admin_are_absent_from_base_compose() -> None:
    home = yaml.safe_load((ROOT / "apps/home-assistant/compose.yaml").read_text(encoding="utf-8"))
    pihole = yaml.safe_load((ROOT / "apps/pihole/compose.yaml").read_text(encoding="utf-8"))
    assert home["services"]["homeassistant"]["privileged"] is False
    assert "/run/dbus:/run/dbus:ro" not in home["services"]["homeassistant"]["volumes"]
    assert "cap_add" not in pihole["services"]["pihole"]


def test_app_features_are_validated_as_safe_identifiers(tmp_path: Path) -> None:
    config = default_config("tester", tmp_path)
    config["apps"] = {"home-assistant": {"selected": True, "features": ["hardware-access"]}}
    validate_config(config)
    config["apps"]["home-assistant"]["features"] = ["../../escape"]
    with pytest.raises(ValidationError):
        validate_config(config)


def test_hook_environment_rejects_unsupported_features(tmp_path: Path) -> None:
    config = default_config("tester", tmp_path)
    config["apps"] = {"home-assistant": {"selected": True, "features": ["dhcp"]}}
    context = AppContext.build(ROOT, config_override=str(tmp_path / "config.json"), non_interactive=True)
    hooks = HookExecutor(context, config, Catalog(ROOT / "apps").load(), CommandRunner())
    with pytest.raises(ValidationError, match="no soportadas"):
        hooks.environment("home-assistant", version="2026.7.3", app_dir=tmp_path / "app", storage_paths={})


def test_feature_overrides_are_generated_only_when_enabled(tmp_path: Path) -> None:
    hook_api = ROOT / "lib/hook-api.sh"
    for app_id, feature, expected in (
        ("home-assistant", "hardware-access", "privileged: true"),
        ("pihole", "dhcp", "NET_ADMIN"),
    ):
        app_dir = tmp_path / app_id
        app_dir.mkdir()
        storage = tmp_path / f"storage-{app_id}"
        storage.mkdir()
        env = os.environ.copy()
        env.update(
            {
                "HOMELAB_LIB_DIR": str(hook_api.parent),
                "HOMELAB_SECRETS_DIR": str(tmp_path / "secrets"),
                "APP_ID": app_id,
                "APP_DIR": str(app_dir),
                "APP_VERSION": "test",
                "APP_DOMAIN": "example.invalid",
                "HOMELAB_TIMEZONE": "Europe/Madrid",
                "HOMELAB_SERVER_IP": "192.0.2.10",
                "HOMELAB_PROXY_NETWORK": "proxy",
                "HOMELAB_ADMIN_USER": "admin",
                "HOMELAB_ADMIN_EMAIL": "admin@example.invalid",
                "HOMELAB_APP_FEATURES_JSON": json.dumps([feature]),
            }
        )
        if app_id == "home-assistant":
            env.update({"STORAGE_CONFIG_LOCATION": str(storage), "STORAGE_BACKUP_LOCATION": str(storage)})
        else:
            env.update({"STORAGE_PIHOLE_CONFIG_PATH": str(storage), "STORAGE_PIHOLE_DNSMASQ_PATH": str(storage)})
        subprocess.run([str(ROOT / f"apps/{app_id}/hooks/configure.sh")], env=env, check=True)
        assert expected in (app_dir / "compose.features.yaml").read_text(encoding="utf-8")
        env["HOMELAB_APP_FEATURES_JSON"] = "[]"
        subprocess.run([str(ROOT / f"apps/{app_id}/hooks/configure.sh")], env=env, check=True)
        assert not (app_dir / "compose.features.yaml").exists()


def test_docker_service_includes_feature_override_before_image_lock(tmp_path: Path) -> None:
    (tmp_path / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (tmp_path / "compose.features.yaml").write_text("services: {}\n", encoding="utf-8")
    (tmp_path / "compose.lock.yaml").write_text("services: {}\n", encoding="utf-8")
    docker = DockerService(CommandRunner())
    assert docker.compose_files(tmp_path) == [
        "-f", "compose.yaml", "-f", "compose.features.yaml", "-f", "compose.lock.yaml"
    ]
    assert docker.compose_files(tmp_path, locked=False) == [
        "-f", "compose.yaml", "-f", "compose.features.yaml"
    ]


def _write_fake_homelab(path: Path, log: Path, exit_codes: dict[str, int]) -> None:
    path.write_text(
        "#!/usr/bin/env bash\n"
        f"printf '%s\\n' \"$*\" >> {log!s}\n"
        "case \" $* \" in\n"
        f"  *' backup '*) exit {exit_codes.get('backup', 0)} ;;\n"
        f"  *' doctor full '*) exit {exit_codes.get('doctor', 0)} ;;\n"
        "esac\nexit 0\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _write_stub(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -eu\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _update_env(tmp_path: Path, *, reboot_required: bool = False, backup_rc: int = 0, doctor_rc: int = 0) -> tuple[dict[str, str], Path, Path]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True)
    calls = tmp_path / "calls.log"
    homelab_calls = tmp_path / "homelab.log"
    _write_stub(fake_bin / "logger", ":\n")
    _write_stub(fake_bin / "apt-get", f"printf 'apt-get %s\\n' \"$*\" >> {calls}\n")
    _write_stub(
        fake_bin / "systemctl",
        f"printf 'systemctl %s\\n' \"$*\" >> {calls}\n"
        "[[ ${1:-} != is-system-running ]] || exit 0\n",
    )
    homelab = tmp_path / "homelab"
    _write_fake_homelab(homelab, homelab_calls, {"backup": backup_rc, "doctor": doctor_rc})
    config = tmp_path / "config.json"
    config.write_text("{}\n", encoding="utf-8")
    reboot_file = tmp_path / "reboot-required"
    if reboot_required:
        reboot_file.write_text("required\n", encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}:/usr/sbin:/usr/bin:/sbin:/bin",
            "HOMELAB_COMMAND": str(homelab),
            "HOMELAB_CONFIG": str(config),
            "HOMELAB_USER": "root",
            "HOMELAB_HOME": "/root",
            "HOMELAB_MAINTENANCE_LOCK": str(tmp_path / "maintenance.lock"),
            "HOMELAB_UPDATE_PENDING_MARKER": str(tmp_path / "pending"),
            "HOMELAB_REBOOT_REQUIRED_FILE": str(reboot_file),
        }
    )
    return env, calls, homelab_calls


def test_system_update_backs_up_and_does_not_reboot_when_unneeded(tmp_path: Path) -> None:
    env, calls, homelab_calls = _update_env(tmp_path)
    subprocess.run([str(ROOT / "system/system-update.sh")], env=env, check=True)
    assert " backup" in homelab_calls.read_text(encoding="utf-8")
    assert "doctor full" in homelab_calls.read_text(encoding="utf-8")
    call_text = calls.read_text(encoding="utf-8")
    assert "apt-get update" in call_text
    assert "apt-get upgrade -y --with-new-pkgs" in call_text
    assert "autoremove" not in call_text
    assert "systemctl reboot" not in call_text


def test_system_update_reboots_only_with_marker_and_reboot_required(tmp_path: Path) -> None:
    env, calls, homelab_calls = _update_env(tmp_path, reboot_required=True)
    subprocess.run([str(ROOT / "system/system-update.sh")], env=env, check=True)
    assert (tmp_path / "pending").is_file()
    assert "systemctl reboot" in calls.read_text(encoding="utf-8")
    assert "doctor full" not in homelab_calls.read_text(encoding="utf-8")


def test_system_update_aborts_before_apt_when_backup_fails(tmp_path: Path) -> None:
    env, calls, _ = _update_env(tmp_path, backup_rc=7)
    result = subprocess.run([str(ROOT / "system/system-update.sh")], env=env, check=False)
    assert result.returncode == 7
    assert not calls.exists() or "apt-get" not in calls.read_text(encoding="utf-8")


def test_system_update_autoremove_is_explicit_opt_in(tmp_path: Path) -> None:
    env, calls, _ = _update_env(tmp_path)
    env["HOMELAB_SYSTEM_AUTOREMOVE"] = "1"
    subprocess.run([str(ROOT / "system/system-update.sh")], env=env, check=True)
    assert "apt-get autoremove -y --purge" in calls.read_text(encoding="utf-8")


def test_post_update_check_removes_marker_only_after_acceptable_diagnosis(tmp_path: Path) -> None:
    env, _, _ = _update_env(tmp_path, doctor_rc=2)
    marker = tmp_path / "pending"
    marker.write_text("pending\n", encoding="utf-8")
    subprocess.run([str(ROOT / "system/post-update-check.sh")], env=env, check=True)
    assert not marker.exists()

    env, _, _ = _update_env(tmp_path / "failure", doctor_rc=1)
    marker = Path(env["HOMELAB_UPDATE_PENDING_MARKER"])
    marker.write_text("pending\n", encoding="utf-8")
    result = subprocess.run([str(ROOT / "system/post-update-check.sh")], env=env, check=False)
    assert result.returncode == 1
    assert marker.exists()


def test_feature_change_forces_reconfigure_and_checksum_is_stable(tmp_path: Path, monkeypatch) -> None:
    from homelab.config import default_config
    from homelab.context import AppContext
    from homelab.db import StateStore
    from homelab.planning import Planner
    from homelab.storage import StorageManager
    from homelab.versions import VersionLockStore

    home = tmp_path / "home"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    context = AppContext.build(ROOT)
    context.paths.prepare()
    catalog = Catalog(ROOT / "apps").load()
    module = catalog.get("home-assistant")
    config = default_config("tester", home)
    config["local_root"] = str(home / "dockers")
    for app_id, item in catalog.active().items():
        config["apps"][app_id] = {
            "selected": app_id == module.id,
            "version": item.versions.recommended,
            "domain": "",
            "access": "none",
            "uses_nas": False,
            "storage_paths": {},
            "features": [],
        }
    storage = StorageManager(context, config, CommandRunner(dry_run=True))
    lock = VersionLockStore(context.paths.versions_lock, "4.1.0")
    from homelab.models.application import deployment_checksum
    original_checksum = deployment_checksum(module.checksum, config["apps"][module.id])
    assert original_checksum == deployment_checksum(module.checksum, config["apps"][module.id])
    with StateStore(context.paths.state_db, context.paths.legacy_state_file) as state:
        paths, uses_nas = storage.resolve_paths(module.id, catalog)
        state.upsert_application(
            module.id,
            version=module.versions.recommended,
            enabled=True,
            uses_nas=uses_nas,
            module_schema=2,
            module_checksum=original_checksum,
            storage_paths=paths,
            image_lock=[],
        )
        unchanged = Planner(catalog, config, state, lock, storage).build()
        assert next(item for item in unchanged.applications if item.app_id == module.id).action == "unchanged"
        config["apps"][module.id]["features"] = ["hardware-access"]
        changed = Planner(catalog, config, state, lock, storage).build()
        assert next(item for item in changed.applications if item.app_id == module.id).action == "reconfigure"


def test_apps_feature_parser_accepts_explicit_security_toggle() -> None:
    from homelab.cli_parser import build_parser

    args = build_parser().parse_args(["apps", "feature", "pihole", "dhcp", "enable"])
    assert args.apps_action == "feature"
    assert args.app_id == "pihole"
    assert args.feature == "dhcp"
    assert args.state == "enable"
