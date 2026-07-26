from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from homelab.errors import BackupError
from homelab.operations.backup_integrity import (
    regular_backup_files,
    safe_backup_path,
    sha256_file,
    verify_checksums,
    write_checksums,
)
from homelab.operations.backup_retention import _managed_backup, prune_filesystem_backups


def test_safe_backup_path_rejects_unsafe_and_escaping_paths(tmp_path: Path) -> None:
    root = tmp_path / "root"; root.mkdir()
    assert safe_backup_path(root, "a/b.txt") == root / "a/b.txt"
    for value in ("", "/absolute", "../escape", "a/../b"):
        with pytest.raises(BackupError, match="insegura"):
            safe_backup_path(root, value)
    outside = tmp_path / "outside"; outside.mkdir()
    link = root / "link"; link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(BackupError, match="fuera"):
        safe_backup_path(root, "link/file")


def test_regular_backup_files_rejects_root_links_directories_files_and_specials(tmp_path: Path) -> None:
    regular = tmp_path / "regular"; regular.mkdir()
    (regular / "a.txt").write_text("abc", encoding="utf-8")
    (regular / "SHA256SUMS").write_text("ignored", encoding="utf-8")
    assert list(regular_backup_files(regular)) == ["a.txt"]
    assert len(sha256_file(regular / "a.txt")) == 64

    missing = tmp_path / "missing"
    with pytest.raises(BackupError, match="directorio regular"): regular_backup_files(missing)
    link_root = tmp_path / "link-root"; link_root.symlink_to(regular, target_is_directory=True)
    with pytest.raises(BackupError): regular_backup_files(link_root)

    root = tmp_path / "dir-link"; root.mkdir(); target = tmp_path / "target"; target.mkdir()
    (root / "linked").symlink_to(target, target_is_directory=True)
    with pytest.raises(BackupError, match="enlace simbólico"): regular_backup_files(root)

    root = tmp_path / "file-link"; root.mkdir(); target_file = tmp_path / "target.txt"; target_file.write_text("x")
    (root / "linked.txt").symlink_to(target_file)
    with pytest.raises(BackupError, match="enlace simbólico"): regular_backup_files(root)

    if hasattr(os, "mkfifo"):
        root = tmp_path / "fifo"; root.mkdir(); os.mkfifo(root / "pipe")
        with pytest.raises(BackupError, match="entrada especial"): regular_backup_files(root)
        root = tmp_path / "dir-fifo"; root.mkdir(); os.mkfifo(root / "pipe")
        # os.walk reports a FIFO in files; covered above. Simulate an invalid directory entry separately.


def test_checksum_verification_rejects_all_manifest_and_content_failures(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "backup"; root.mkdir(); (root / "a.txt").write_text("hello", encoding="utf-8")
    write_checksums(root)
    assert oct((root / "SHA256SUMS").stat().st_mode & 0o777) == "0o600"
    verify_checksums(root)

    checksum = root / "SHA256SUMS"
    checksum.unlink()
    with pytest.raises(BackupError, match="Falta"): verify_checksums(root)
    checksum.symlink_to(root / "a.txt")
    with pytest.raises(BackupError, match="Falta"): verify_checksums(root)
    checksum.unlink()

    invalid_lines = [
        "not-a-line",
        f"{'g'*64}  a.txt",
        f"{'0'*64} *a.txt",
    ]
    for line in invalid_lines:
        checksum.write_text(line + "\n", encoding="utf-8")
        with pytest.raises(BackupError, match="Línea de checksum inválida"): verify_checksums(root)

    digest = sha256_file(root / "a.txt")
    checksum.write_text(f"{digest}  a.txt\n{digest}  a.txt\n", encoding="utf-8")
    with pytest.raises(BackupError, match="duplicado"): verify_checksums(root)

    checksum.write_text(f"{digest}  missing.txt\n", encoding="utf-8")
    with pytest.raises(BackupError, match="Fichero de backup inválido"): verify_checksums(root)

    checksum.write_text(f"{digest}  a.txt\n", encoding="utf-8")
    (root / "extra.txt").write_text("extra", encoding="utf-8")
    with pytest.raises(BackupError, match="sobran"): verify_checksums(root)
    (root / "extra.txt").unlink()
    import homelab.operations.backup_integrity as integrity
    original_regular = integrity.regular_backup_files
    monkeypatch.setattr(integrity, "regular_backup_files", lambda _root: {})
    with pytest.raises(BackupError, match="faltan"): verify_checksums(root)
    monkeypatch.setattr(integrity, "regular_backup_files", original_regular)

    (root / "a.txt").write_text("changed", encoding="utf-8")
    with pytest.raises(BackupError, match="Checksum incorrecto"): verify_checksums(root)


def make_backup(root: Path, name: str, *, manifest: object | None = None, checksums: bool = True) -> Path:
    item = root / name; item.mkdir()
    data = manifest if manifest is not None else {"backup_id": name, "created_at": "2025-01-01T00:00:00+00:00"}
    (item / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    if checksums: (item / "SHA256SUMS").write_text("", encoding="utf-8")
    return item


def test_retention_managed_backup_negative_matrix_and_pruning(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "backups"; root.mkdir()
    valid_name = "2025-01-01_00-00-00-abcdef12"
    valid = make_backup(root, valid_name)
    parsed = _managed_backup(root, valid)
    assert parsed and parsed[0].tzinfo is not None

    link = root / "2025-01-02_00-00-00-abcdef12"; link.symlink_to(valid, target_is_directory=True)
    assert _managed_backup(root, link) is None
    assert _managed_backup(root, root / "bad-name") is None
    file_item = root / "2025-01-03_00-00-00-abcdef12"; file_item.write_text("x")
    assert _managed_backup(root, file_item) is None

    missing = make_backup(root, "2025-01-04_00-00-00-abcdef12", checksums=False)
    assert _managed_backup(root, missing) is None
    bad_json = make_backup(root, "2025-01-05_00-00-00-abcdef12"); (bad_json / "manifest.json").write_text("{")
    assert _managed_backup(root, bad_json) is None
    wrong_id = make_backup(root, "2025-01-06_00-00-00-abcdef12", manifest={"backup_id": "wrong", "created_at": "x"})
    assert _managed_backup(root, wrong_id) is None
    bad_time = make_backup(root, "2025-01-07_00-00-00-abcdef12", manifest={"backup_id": "2025-01-07_00-00-00-abcdef12", "created_at": "bad"})
    assert _managed_backup(root, bad_time) is None
    naive = make_backup(root, "2025-01-08_00-00-00-abcdef12", manifest={"backup_id": "2025-01-08_00-00-00-abcdef12", "created_at": "2025-01-08T00:00:00"})
    assert _managed_backup(root, naive)[0].tzinfo == timezone.utc  # type: ignore[index]

    with pytest.raises(BackupError, match="al menos un backup"): prune_filesystem_backups(root, 0)

    clean = tmp_path / "clean"; clean.mkdir()
    names = [
        "2025-01-01_00-00-00-aaaaaaaa",
        "2025-01-02_00-00-00-bbbbbbbb",
        "2025-01-03_00-00-00-cccccccc",
    ]
    for index, name in enumerate(names, 1):
        make_backup(clean, name, manifest={"backup_id": name, "created_at": f"2025-01-0{index}T00:00:00+00:00"})
    prune_filesystem_backups(clean, 1)
    assert [p.name for p in clean.iterdir()] == [names[-1]]


def test_retention_rejects_path_that_changes_during_deletion(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "root"; root.mkdir()
    old = make_backup(root, "2025-01-01_00-00-00-aaaaaaaa")
    new = make_backup(root, "2025-01-02_00-00-00-bbbbbbbb", manifest={"backup_id":"2025-01-02_00-00-00-bbbbbbbb", "created_at":"2025-01-02T00:00:00+00:00"})
    # Force the post-validation symlink guard without mutating the filesystem racefully.
    original = Path.is_symlink
    calls = {old: 0}
    def changing_symlink(self):
        if self == old:
            calls[old] += 1
            return calls[old] >= 2
        return original(self)
    monkeypatch.setattr(Path, "is_symlink", changing_symlink)
    with pytest.raises(BackupError, match="inseguro"): prune_filesystem_backups(root, 1)
