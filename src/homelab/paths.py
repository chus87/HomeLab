from __future__ import annotations

import os
import pwd
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigurationError


def calling_user() -> tuple[str, Path]:
    current = pwd.getpwuid(os.getuid())
    user = os.environ.get("SUDO_USER") or os.environ.get("USER") or current.pw_name
    try:
        home = Path(pwd.getpwnam(user).pw_dir)
    except KeyError:
        # Los contenedores y algunos entornos de CI pueden definir USER sin
        # crear una entrada equivalente en /etc/passwd. En ese caso se usa
        # HOME cuando está disponible y, como último recurso, la cuenta real.
        configured_home = os.environ.get("HOME")
        if configured_home:
            home = Path(configured_home)
        else:
            user = current.pw_name
            home = Path(current.pw_dir)
    return user, home


def ensure_not_symlink(path: Path, *, label: str = "ruta") -> None:
    if path.is_symlink():
        raise ConfigurationError(f"Se rechaza un enlace simbólico como {label}: {path}")


def managed_child(path: Path, root: Path) -> Path:
    root_resolved = root.expanduser().resolve(strict=False)
    path_resolved = path.expanduser().resolve(strict=False)
    try:
        path_resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ConfigurationError(f"La ruta {path} escapa de la raíz gestionada {root}") from exc
    return path_resolved


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    source_root: Path
    user: str
    home: Path
    config_dir: Path
    state_dir: Path
    cache_dir: Path
    config_file: Path
    versions_lock: Path
    state_db: Path
    legacy_state_file: Path
    secrets_dir: Path
    logs_dir: Path
    journal_file: Path
    locks_dir: Path
    credentials_file: Path

    @classmethod
    def build(cls, source_root: Path, config_override: str | None = None) -> "RuntimePaths":
        user, home = calling_user()
        config_dir = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / "homelab"
        state_dir = Path(os.environ.get("XDG_STATE_HOME", home / ".local/state")) / "homelab"
        cache_dir = Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / "homelab"
        config_file = Path(config_override).expanduser() if config_override else config_dir / "config.json"
        credentials_file = Path(os.environ.get("HOMELAB_CREDENTIALS_FILE", "/home/credenciales.txt"))
        return cls(
            source_root=source_root.resolve(),
            user=user,
            home=home,
            config_dir=config_dir,
            state_dir=state_dir,
            cache_dir=cache_dir,
            config_file=config_file,
            versions_lock=config_dir / "versions.lock.json",
            state_db=state_dir / "state.db",
            legacy_state_file=state_dir / "state.json",
            secrets_dir=config_dir / "secrets",
            logs_dir=state_dir / "logs",
            journal_file=state_dir / "journal.jsonl",
            locks_dir=state_dir / "locks",
            credentials_file=credentials_file,
        )

    def prepare(self) -> None:
        for directory, mode in (
            (self.config_dir, 0o700),
            (self.state_dir, 0o700),
            (self.cache_dir, 0o700),
            (self.secrets_dir, 0o700),
            (self.logs_dir, 0o700),
            (self.locks_dir, 0o700),
            (self.locks_dir / "apps", 0o700),
        ):
            ensure_not_symlink(directory, label="directorio gestionado")
            directory.mkdir(parents=True, exist_ok=True)
            os.chmod(directory, mode)
