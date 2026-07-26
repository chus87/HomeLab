from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from homelab.catalog import Catalog
from homelab.errors import ConfigurationError, NasUnavailableError
from homelab.runner import CommandResult
from homelab.storage import MIN_BACKUP_FREE_BYTES, NasStatus, StorageManager

ROOT = Path(__file__).resolve().parents[2]


class FakeRunner:
    def __init__(self, results: list[CommandResult] | None = None) -> None:
        self.results = list(results or [])
        self.calls: list[tuple[str, ...]] = []

    def run(self, args, **_kwargs) -> CommandResult:
        command = tuple(str(item) for item in args)
        self.calls.append(command)
        if self.results:
            return self.results.pop(0)
        return CommandResult(command, 0, "", "", 0.0)


def _result(stdout: str = "", code: int = 0, stderr: str = "") -> CommandResult:
    return CommandResult((), code, stdout, stderr, 0.0)


def _manager(
    tmp_path: Path,
    *,
    runner: FakeRunner | None = None,
    dry_run: bool = True,
    allow_insecure: bool = False,
    nas_mount: str = "",
    nas_root: str = "",
) -> StorageManager:
    context = SimpleNamespace(dry_run=dry_run, allow_insecure_permissions=allow_insecure)
    config = {
        "local_root": str(tmp_path / "local"),
        "storage": {
            "mode": "auto",
            "active_backend": "local",
            "pinned": False,
            "nas_mount": nas_mount,
            "nas_root": nas_root,
            "backup_root": "",
        },
        "apps": {},
    }
    return StorageManager(context, config, runner or FakeRunner())  # type: ignore[arg-type]


def test_mount_parsing_ignores_malformed_lines_and_uses_last_specific_result(tmp_path: Path) -> None:
    runner = FakeRunner(
        [
            _result("/mnt/uno nfs4\nmalformada\n/mnt/con espacios cifs\n"),
            _result("\n/mnt/root nfs\n/mnt/root/sub nfs4\n"),
        ]
    )
    manager = _manager(tmp_path, runner=runner)

    assert manager.network_mounts() == [
        (Path("/mnt/uno"), "nfs4"),
        (Path("/mnt/con espacios"), "cifs"),
    ]
    assert manager._find_mount(Path("/mnt/root/sub/file")) == (Path("/mnt/root/sub"), "nfs4")


def test_nas_status_covers_missing_wrong_unsupported_sentinel_and_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    no_mounts = _manager(tmp_path)
    monkeypatch.setattr(no_mounts, "network_mounts", lambda: [])
    assert no_mounts.nas_status().detail == "No hay montajes NFS/SMB"

    configured = tmp_path / "nas"
    wrong = _manager(tmp_path, nas_mount=str(configured), nas_root=str(configured / "dockers"))
    monkeypatch.setattr(wrong, "_find_mount", lambda _path: (None, ""))
    assert wrong.nas_status().detail == "La ruta no es un montaje"
    monkeypatch.setattr(wrong, "_find_mount", lambda _path: (tmp_path, "nfs"))
    assert "punto de montaje real" in wrong.nas_status().detail
    monkeypatch.setattr(wrong, "_find_mount", lambda _path: (configured, "ext4"))
    assert "no admitido" in wrong.nas_status().detail

    monkeypatch.setattr(wrong, "_find_mount", lambda _path: (configured, "nfs4"))
    assert "Falta la sentinela" in wrong.nas_status().detail
    sentinel = configured / "dockers" / ".homelab-nas"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("homelab\n", encoding="utf-8")
    status = wrong.nas_status()
    assert status == NasStatus(True, configured, "nfs4", "NAS disponible")


def test_require_nas_path_rejects_missing_root_remount_wrong_fs_and_low_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mount = tmp_path / "nas"
    mount.mkdir()
    manager = _manager(tmp_path, nas_mount=str(mount), nas_root="")
    monkeypatch.setattr(manager, "nas_status", lambda: NasStatus(True, mount, "nfs", "ok"))
    with pytest.raises(NasUnavailableError, match="raíz NAS"):
        manager.require_nas_path(mount / "dockers")

    root = mount / "dockers"
    root.mkdir()
    manager.config["storage"]["nas_root"] = str(root)
    monkeypatch.setattr(manager, "_find_mount", lambda _path: (tmp_path / "otro", "nfs"))
    with pytest.raises(NasUnavailableError, match="ya no pertenece"):
        manager.require_nas_path(root / "app")
    monkeypatch.setattr(manager, "_find_mount", lambda _path: (mount, "ext4"))
    with pytest.raises(NasUnavailableError, match="NFS/SMB"):
        manager.require_nas_path(root / "app")
    monkeypatch.setattr(manager, "_find_mount", lambda _path: (mount, "nfs"))
    monkeypatch.setattr(
        "homelab.storage.os.statvfs",
        lambda _path: SimpleNamespace(f_bavail=1, f_frsize=1024),
    )
    with pytest.raises(NasUnavailableError, match="Espacio insuficiente"):
        manager.require_nas_path(root / "app", min_free_bytes=MIN_BACKUP_FREE_BYTES)


def test_require_nas_write_probe_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mount = tmp_path / "nas"
    root = mount / "dockers"
    target = root / "app"
    target.mkdir(parents=True)
    manager = _manager(
        tmp_path,
        dry_run=False,
        nas_mount=str(mount),
        nas_root=str(root),
    )
    monkeypatch.setattr(manager, "nas_status", lambda: NasStatus(True, mount, "nfs", "ok"))
    monkeypatch.setattr(manager, "_find_mount", lambda _path: (mount, "nfs"))

    assert manager.require_nas_path(target, require_write=True).available
    assert not list(target.glob(".homelab-write-test-*"))


def test_backup_and_installed_path_validation_reject_symlinks_and_sibling_prefixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = tmp_path / "local"
    local.mkdir()
    nas = tmp_path / "nas" / "dockers"
    nas.mkdir(parents=True)
    manager = _manager(tmp_path, nas_root=str(nas))
    manager.config["local_root"] = str(local)
    monkeypatch.setattr(manager, "require_nas_path", lambda *_args, **_kwargs: pytest.fail("no es NAS"))

    sibling = tmp_path / "nas" / "dockers2" / "backup"
    with pytest.raises(ConfigurationError):
        manager.validate_backup_root(sibling)

    valid = local / "app" / "data"
    valid.mkdir(parents=True)
    manager.validate_installed_paths({"data": str(valid)})
    link = local / "link"
    link.symlink_to(valid, target_is_directory=True)
    with pytest.raises(ConfigurationError, match="simbólica"):
        manager.validate_installed_paths({"data": str(link)})
    with pytest.raises(ConfigurationError, match="no existe"):
        manager.validate_installed_paths({"data": str(local / "missing")})


def test_configure_automatic_respects_pin_and_selects_local_or_nas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _manager(tmp_path)
    pinned = {"pinned": True, "active_backend": "manual"}
    assert manager.configure_automatic(pinned) == pinned

    monkeypatch.setattr(manager, "network_mounts", lambda: [])
    local = manager.configure_automatic()
    assert local["active_backend"] == "local"
    assert local["backup_root"] == str(Path(manager.config["local_root"]) / "backups")

    manager.config["storage"].update({"pinned": False, "mode": "auto"})
    monkeypatch.setattr(manager, "network_mounts", lambda: [(tmp_path / "nas", "nfs")])
    remote = manager.configure_automatic()
    assert remote == {
        **manager.config["storage"],
        "active_backend": "nas",
        "pinned": True,
        "nas_mount": str(tmp_path / "nas"),
        "nas_root": str(tmp_path / "nas" / "dockers"),
        "backup_root": str(tmp_path / "nas" / "dockers" / "backups"),
    }


def test_saved_paths_use_real_ancestry_not_text_prefix(tmp_path: Path) -> None:
    manager = _manager(tmp_path, nas_root=str(tmp_path / "nas" / "dockers"))
    manager.config["apps"] = {
        "pihole": {"storage_paths": {"data": str(tmp_path / "nas" / "dockers2" / "data")}}
    }

    paths, uses_nas = manager.resolve_paths("pihole", Catalog(ROOT / "apps").load())

    assert paths["data"].endswith("dockers2/data")
    assert uses_nas is False


def test_apply_permissions_uses_acl_chown_insecure_fallback_or_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "data"
    path.mkdir()
    resource = SimpleNamespace(id="data", write_ids=((1000, 1000),), fallback_mode=0o750)

    acl_runner = FakeRunner([_result(code=0)])
    acl = _manager(tmp_path, runner=acl_runner, dry_run=False)
    monkeypatch.setattr("homelab.storage.shutil.which", lambda _name: "/usr/bin/setfacl")
    modes: list[int] = []
    monkeypatch.setattr("homelab.storage.os.chmod", lambda _path, mode: modes.append(mode))
    acl.apply_permissions("demo", resource, path)
    assert modes == [0o2770]

    chown_runner = FakeRunner([_result(code=1), _result(code=0), _result(code=0)])
    chown = _manager(tmp_path, runner=chown_runner, dry_run=False)
    chown.apply_permissions("demo", resource, path)
    assert any(call[:2] == ("sudo", "chmod") for call in chown_runner.calls)

    insecure_runner = FakeRunner([_result(code=1), _result(code=1)])
    insecure = _manager(tmp_path, runner=insecure_runner, dry_run=False, allow_insecure=True)
    insecure.apply_permissions("demo", resource, path)
    assert modes[-1] == 0o777

    strict_runner = FakeRunner([_result(code=1), _result(code=1)])
    strict = _manager(tmp_path, runner=strict_runner, dry_run=False)
    with pytest.raises(ConfigurationError, match="no se pudieron aplicar"):
        strict.apply_permissions("demo", resource, path)
