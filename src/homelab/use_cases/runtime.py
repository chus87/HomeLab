from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..self_runtime import RuntimeManager
from ..systemd import SystemdInstaller


@dataclass(frozen=True, slots=True)
class RuntimeResult:
    action: str
    status: dict[str, str] | None = None
    installed_path: Path | None = None


class RuntimeUseCases:
    def __init__(
        self,
        manager_factory: Callable[[], RuntimeManager],
        systemd_factory: Callable[[], SystemdInstaller],
    ) -> None:
        self.manager_factory = manager_factory
        self.systemd_factory = systemd_factory

    def execute(self, action: str, *, keep: int = 3) -> RuntimeResult:
        manager = self.manager_factory()
        if action in {"install", "update"}:
            return RuntimeResult(action, installed_path=manager.install())
        if action == "status":
            return RuntimeResult(action, status=manager.status())
        if action == "rollback":
            manager.rollback()
        elif action == "verify":
            manager.verify()
        elif action == "prune":
            manager.prune(keep)
        else:
            raise ValueError(f"Acción de runtime desconocida: {action}")
        return RuntimeResult(action)

    def install_timers(self) -> RuntimeResult:
        manager = self.manager_factory()
        path = manager.install()
        self.systemd_factory().install_all()
        return RuntimeResult("timers", installed_path=path)
