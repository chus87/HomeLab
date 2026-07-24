from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

from .context import AppContext
from .errors import CommandError
from .runner import CommandRunner


class RuntimeManager:
    def __init__(self, context: AppContext, runner: CommandRunner) -> None:
        self.context = context
        self.runner = runner
        self.base = Path(os.environ.get("HOMELAB_RUNTIME_BASE", "/opt/homelab-installer"))
        self.binary = Path(os.environ.get("HOMELAB_RUNTIME_BIN", "/usr/local/bin/homelab"))

    def release_id(self) -> str:
        version = (self.context.source_root / "VERSION").read_text(encoding="utf-8").strip()
        digest = hashlib.sha256()
        for path in sorted(item for item in self.context.source_root.rglob("*") if item.is_file() and not any(part in {"dist", ".git", ".venv", "venv", "__pycache__"} for part in item.relative_to(self.context.source_root).parts)):
            digest.update(path.relative_to(self.context.source_root).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return f"{version}-{digest.hexdigest()[:12]}"

    def install(self) -> Path:
        release_id = self.release_id()
        releases = self.base / "releases"
        target = releases / release_id
        staged = releases / f".{release_id}.new-{os.getpid()}"
        self.runner.run(["sudo", "install", "-d", "-m", "0755", str(releases)])
        if not target.exists():
            self.runner.run(["sudo", "rm", "-rf", str(staged)], check=False)
            self.runner.run(["sudo", "mkdir", "-p", str(staged)])
            self.runner.run(["sudo", "cp", "-a", f"{self.context.source_root}/.", f"{staged}/"])
            self.runner.run(["sudo", "rm", "-rf", str(staged / "dist"), str(staged / ".git"), str(staged / ".venv"), str(staged / "venv")], check=False)
            self.runner.run(["sudo", "python3", "-m", "venv", str(staged / "venv")], timeout=600)
            self.runner.run(["sudo", str(staged / "venv/bin/pip"), "install", "--disable-pip-version-check", "-r", str(staged / "requirements.lock")], timeout=1800)
            self.runner.run(["sudo", str(staged / "venv/bin/python"), "-m", "compileall", "-q", str(staged / "src")])
            self.runner.run(["sudo", "mv", str(staged), str(target)])
        current_target = self.runner.run(["readlink", "-f", str(self.base / "current")], check=False).stdout.strip()
        if current_target and Path(current_target) != target and Path(current_target).is_dir():
            self.runner.run(["sudo", "ln", "-sfn", current_target, str(self.base / "previous.new")])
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
        return {"current": resolved(self.base / "current"), "previous": resolved(self.base / "previous"), "binary": str(self.binary)}

    def rollback(self) -> None:
        current = self.runner.run(["readlink", "-f", str(self.base / "current")], check=False).stdout.strip()
        previous = self.runner.run(["readlink", "-f", str(self.base / "previous")], check=False).stdout.strip()
        if not current or not previous:
            raise CommandError("No hay runtime anterior disponible")
        self.runner.run(["sudo", "ln", "-sfn", previous, str(self.base / "current.new")])
        self.runner.run(["sudo", "mv", "-Tf", str(self.base / "current.new"), str(self.base / "current")])
        self.runner.run(["sudo", "ln", "-sfn", current, str(self.base / "previous.new")])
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
        protected = {
            Path(self.status()["current"]).resolve(),
            Path(self.status()["previous"]).resolve(),
        }
        candidates = sorted((item for item in releases.iterdir() if item.is_dir() and not item.name.startswith(".")), key=lambda item: item.stat().st_mtime, reverse=True)
        removable = [item for item in candidates if item.resolve() not in protected][max(0, keep - len(protected)):]
        for path in removable:
            self.runner.run(["sudo", "rm", "-rf", str(path)])
