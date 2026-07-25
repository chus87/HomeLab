#!/usr/bin/env python3
from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True

from generate_provenance import generate_provenance
from generate_sbom import write_sboms
from supply_chain import sha256

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
NAME = "homelab-installer"
PREFIX = f"{NAME}-{VERSION}"
DIST = ROOT / "dist"
EPOCH = int(os.environ.get("SOURCE_DATE_EPOCH", "1767225600"))

EXCLUDED_PARTS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "htmlcov",
    "venv",
}
EXCLUDED_NAMES = {
    ".coverage",
    "coverage.xml",
    "RELEASE-MANIFEST.json",
    "SHA256SUMS.txt",
    "SBOM.cdx.json",
    "SBOM.spdx.json",
}
EXCLUDED_SUFFIXES = {".log", ".pyc", ".pyo", ".zip", ".tar.gz", ".sha256"}
EXCLUDED_PREFIXES = ("CAMBIOS_FASE_", "VALIDACION_FASE_")


def is_source_file(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    if not path.is_file() or any(part in EXCLUDED_PARTS for part in relative.parts):
        return False
    if path.name in EXCLUDED_NAMES or path.name.startswith(EXCLUDED_PREFIXES):
        return False
    return not any(path.name.endswith(suffix) for suffix in EXCLUDED_SUFFIXES)


def source_files() -> list[Path]:
    return [path for path in sorted(ROOT.rglob("*")) if is_source_file(path)]



def copy_source_tree(destination: Path) -> None:
    for source in source_files():
        target = destination / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def stage_files(stage_root: Path) -> list[Path]:
    return [path for path in sorted(stage_root.rglob("*")) if path.is_file()]


def write_internal_manifests(stage_root: Path) -> None:
    entries: list[dict[str, object]] = []
    for path in stage_files(stage_root):
        if path.name in {"SHA256SUMS.txt", "RELEASE-MANIFEST.json"}:
            continue
        entries.append(
            {
                "path": path.relative_to(stage_root).as_posix(),
                "sha256": sha256(path),
                "size": path.stat().st_size,
                "mode": oct(path.stat().st_mode & 0o777),
            }
        )

    (stage_root / "RELEASE-MANIFEST.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "project": NAME,
                "version": VERSION,
                "source_date_epoch": EPOCH,
                "files": entries,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (stage_root / "SHA256SUMS.txt").write_text(
        "\n".join(f"{item['sha256']}  {item['path']}" for item in entries) + "\n",
        encoding="utf-8",
    )


def build_zip(stage_root: Path, destination: Path) -> None:
    destination.unlink(missing_ok=True)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source in stage_files(stage_root):
            relative = Path(PREFIX) / source.relative_to(stage_root)
            info = zipfile.ZipInfo(relative.as_posix(), (2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (source.stat().st_mode & 0xFFFF) << 16
            archive.writestr(
                info,
                source.read_bytes(),
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )


def build_tar_gz(stage_root: Path, destination: Path) -> None:
    destination.unlink(missing_ok=True)
    with destination.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=EPOCH) as gz:
            with tarfile.open(fileobj=gz, mode="w") as archive:
                for source in stage_files(stage_root):
                    relative = Path(PREFIX) / source.relative_to(stage_root)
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
        f"{sha256(path)}  {path.name}\n",
        encoding="utf-8",
    )


def build_release() -> tuple[Path, Path]:
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="homelab-release-stage-") as temporary:
        stage_root = Path(temporary) / PREFIX
        stage_root.mkdir()
        copy_source_tree(stage_root)
        sbom_paths = write_sboms(stage_root)
        write_internal_manifests(stage_root)

        zip_path = DIST / f"{PREFIX}.zip"
        tar_path = DIST / f"{PREFIX}.tar.gz"
        build_zip(stage_root, zip_path)
        build_tar_gz(stage_root, tar_path)
        write_external_checksum(zip_path)
        write_external_checksum(tar_path)

        for source in sbom_paths:
            destination = DIST / source.name
            shutil.copy2(source, destination)
            write_external_checksum(destination)

    generate_provenance()
    return zip_path, tar_path


def main() -> int:
    for artifact in build_release():
        print(artifact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
