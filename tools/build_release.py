#!/usr/bin/env python3
from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
NAME = "homelab-installer"
PREFIX = f"{NAME}-{VERSION}"
DIST = ROOT / "dist"
DIST.mkdir(exist_ok=True)
EPOCH = int(os.environ.get("SOURCE_DATE_EPOCH", "1767225600"))
EXCLUDES = {
    ".coverage",
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "coverage.xml",
    "dist",
    "htmlcov",
    "venv",
}


def source_files() -> list[Path]:
    result: list[Path] = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or any(part in EXCLUDES for part in path.relative_to(ROOT).parts):
            continue
        result.append(path)
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def refresh_manifests() -> None:
    manifest = []
    for path in source_files():
        if path.name in {"SHA256SUMS.txt", "RELEASE-MANIFEST.json"}:
            continue
        manifest.append(
            {
                "path": path.relative_to(ROOT).as_posix(),
                "sha256": sha256(path),
                "size": path.stat().st_size,
                "mode": oct(path.stat().st_mode & 0o777),
            }
        )
    (ROOT / "RELEASE-MANIFEST.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "project": NAME,
                "version": VERSION,
                "source_date_epoch": EPOCH,
                "files": manifest,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (ROOT / "SHA256SUMS.txt").write_text(
        "\n".join(f"{item['sha256']}  {item['path']}" for item in manifest) + "\n",
        encoding="utf-8",
    )


def build_zip(path: Path) -> None:
    path.unlink(missing_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source in source_files():
            relative = Path(PREFIX) / source.relative_to(ROOT)
            info = zipfile.ZipInfo(relative.as_posix(), (2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (source.stat().st_mode & 0xFFFF) << 16
            archive.writestr(
                info,
                source.read_bytes(),
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )


def build_tar_gz(path: Path) -> None:
    path.unlink(missing_ok=True)
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=EPOCH) as gz:
            with tarfile.open(fileobj=gz, mode="w") as archive:
                for source in source_files():
                    relative = Path(PREFIX) / source.relative_to(ROOT)
                    info = archive.gettarinfo(str(source), relative.as_posix())
                    info.uid = 0
                    info.gid = 0
                    info.uname = "root"
                    info.gname = "root"
                    info.mtime = EPOCH
                    with source.open("rb") as handle:
                        archive.addfile(info, handle)


def write_external_checksum(path: Path) -> None:
    path.with_name(path.name + ".sha256").write_text(
        f"{sha256(path)}  {path.name}\n", encoding="utf-8"
    )


subprocess.run([sys.executable, str(ROOT / "tools/generate_sbom.py")], check=True, cwd=ROOT)
refresh_manifests()
zip_path = DIST / f"{PREFIX}.zip"
tar_path = DIST / f"{PREFIX}.tar.gz"
build_zip(zip_path)
build_tar_gz(tar_path)
write_external_checksum(zip_path)
write_external_checksum(tar_path)
for sbom_name in ("SBOM.cdx.json", "SBOM.spdx.json"):
    destination = DIST / sbom_name
    shutil.copy2(ROOT / sbom_name, destination)
    write_external_checksum(destination)
subprocess.run([sys.executable, str(ROOT / "tools/generate_provenance.py")], check=True, cwd=ROOT)
print(zip_path)
print(tar_path)
