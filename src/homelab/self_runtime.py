from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .context import AppContext
from .errors import CommandError
from .runner import CommandRunner

DEFAULT_RUNTIME_BASE = Path("/opt/homelab-installer")
DEFAULT_RUNTIME_BINARY = Path("/usr/local/bin/homelab")


class RuntimeManager:
    def __init__(
        self,
        context: AppContext,
        runner: CommandRunner,
        *,
        base: Path | None = None,
        binary: Path | None = None,
    ) -> None:
        self.context = context
        self.runner = runner
        self.base = (base or DEFAULT_RUNTIME_BASE).absolute()
        self.binary = (binary or DEFAULT_RUNTIME_BINARY).absolute()
        self._validate_layout()

    def _validate_layout(self) -> None:
        if self.base == Path("/") or len(self.base.parts) < 3:
            raise CommandError(f"Ruta base del runtime no segura: {self.base}")
        if self.binary == Path("/") or len(self.binary.parts) < 3:
            raise CommandError(f"Ruta del binario no segura: {self.binary}")
        if self.base == self.binary or self.base in self.binary.parents:
            raise CommandError("La ruta del binario no puede estar dentro del runtime")
        if self.base.is_symlink():
            raise CommandError(f"La ruta base del runtime no puede ser un enlace simbólico: {self.base}")
        releases = self.base / "releases"
        if releases.is_symlink():
            raise CommandError(f"El directorio de releases no puede ser un enlace simbólico: {releases}")

    def _release_path(self, path: Path, *, allow_staged: bool = False) -> Path:
        releases = (self.base / "releases").absolute()
        candidate = path.absolute()
        if candidate.parent != releases:
            raise CommandError(f"Se rechaza una ruta fuera del directorio de releases: {candidate}")
        if candidate.name in {"", ".", ".."}:
            raise CommandError(f"Nombre de release no seguro: {candidate.name!r}")
        if candidate.name.startswith(".") and not allow_staged:
            raise CommandError(f"Se rechaza una release temporal: {candidate}")
        return candidate

    def _safe_remove_release(self, path: Path, *, allow_staged: bool = False) -> None:
        candidate = self._release_path(path, allow_staged=allow_staged)
        self.runner.run(["sudo", "rm", "-rf", "--", str(candidate)], check=False)

    def release_id(self) -> str:
        version = (self.context.source_root / "VERSION").read_text(encoding="utf-8").strip()
        digest = hashlib.sha256()
        for path in sorted(
            item
            for item in self.context.source_root.rglob("*")
            if item.is_file()
            and not any(
                part in {"dist", ".git", ".venv", "venv", "__pycache__"}
                for part in item.relative_to(self.context.source_root).parts
            )
        ):
            digest.update(path.relative_to(self.context.source_root).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return f"{version}-{digest.hexdigest()[:12]}"

    def install(self) -> Path:
        release_id = self.release_id()
        releases = self.base / "releases"
        target = self._release_path(releases / release_id)
        staged = self._release_path(releases / f".{release_id}.new-{os.getpid()}", allow_staged=True)
        self.runner.run(["sudo", "install", "-d", "-m", "0755", str(releases)])
        if target.is_symlink():
            raise CommandError(f"La release de destino no puede ser un enlace simbólico: {target}")
        if not target.exists():
            self._safe_remove_release(staged, allow_staged=True)
            self.runner.run(["sudo", "mkdir", "-p", str(staged)])
            self.runner.run(["sudo", "cp", "-a", f"{self.context.source_root}/.", f"{staged}/"])
            self.runner.run(
                [
                    "sudo",
                    "rm",
                    "-rf",
                    "--",
                    str(staged / "dist"),
                    str(staged / ".git"),
                    str(staged / ".venv"),
                    str(staged / "venv"),
                ],
                check=False,
            )
            self.runner.run(["sudo", "python3", "-m", "venv", str(staged / "venv")], timeout=600)
            self.runner.run(
                [
                    "sudo",
                    str(staged / "venv/bin/pip"),
                    "install",
                    "--disable-pip-version-check",
                    "--require-hashes",
                    "--only-binary=:all:",
                    "--no-deps",
                    "-r",
                    str(staged / "requirements.lock"),
                ],
                timeout=1800,
            )
            self.runner.run(
                ["sudo", str(staged / "venv/bin/python"), "-m", "compileall", "-q", str(staged / "src")]
            )
            self.runner.run(["sudo", "mv", str(staged), str(target)])
        current_target = self.runner.run(["readlink", "-f", str(self.base / "current")], check=False).stdout.strip()
        if current_target and Path(current_target) != target and Path(current_target).is_dir():
            previous_target = self._release_path(Path(current_target))
            self.runner.run(["sudo", "ln", "-sfn", str(previous_target), str(self.base / "previous.new")])
            self.runner.run(["sudo", "mv", "-Tf", str(self.base / "previous.new"), str(self.base / "previous")])
        self.runner.run(["sudo", "ln", "-sfn", str(target), str(self.base / "current.new")])
        self.runner.run(["sudo", "mv", "-Tf", str(self.base / "current.new"), str(self.base / "current")])
        self.runner.run(["sudo", "ln", "-sfn", str(self.base / "current/homelab"), str(self.binary)])
        self.verify()
        return target

    def status(self) -> dict[str, str]:
        def resolved(path: Path) -> str:
            result = self.runner.run(["readlink", "-f", str(path)], check=False)
            return result.stdout.strip() or "no disponible"

        return {
            "current": resolved(self.base / "current"),
            "previous": resolved(self.base / "previous"),
            "binary": str(self.binary),
        }

    def rollback(self) -> None:
        current_raw = self.runner.run(["readlink", "-f", str(self.base / "current")], check=False).stdout.strip()
        previous_raw = self.runner.run(["readlink", "-f", str(self.base / "previous")], check=False).stdout.strip()
        if not current_raw or not previous_raw:
            raise CommandError("No hay runtime anterior disponible")
        current = self._release_path(Path(current_raw))
        previous = self._release_path(Path(previous_raw))
        self.runner.run(["sudo", "ln", "-sfn", str(previous), str(self.base / "current.new")])
        self.runner.run(["sudo", "mv", "-Tf", str(self.base / "current.new"), str(self.base / "current")])
        self.runner.run(["sudo", "ln", "-sfn", str(current), str(self.base / "previous.new")])
        self.runner.run(["sudo", "mv", "-Tf", str(self.base / "previous.new"), str(self.base / "previous")])
        self.verify()

    def verify(self) -> None:
        executable = self.base / "current/homelab"
        python = self.base / "current/venv/bin/python"
        if not executable.exists() or not python.exists():
            raise CommandError("Runtime incompleto")
        self.runner.run([str(executable), "--non-interactive", "catalog"], timeout=120)

    def prune(self, keep: int = 3) -> None:
        releases = self.base / "releases"
        protected: set[Path] = set()
        for key in ("current", "previous"):
            value = self.status()[key]
            if value != "no disponible":
                protected.add(self._release_path(Path(value)).resolve())
        candidates = sorted(
            (
                item
                for item in releases.iterdir()
                if item.is_dir() and not item.is_symlink() and not item.name.startswith(".")
            ),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        removable = [item for item in candidates if item.resolve() not in protected][max(0, keep - len(protected)) :]
        for path in removable:
            self._safe_remove_release(path)
