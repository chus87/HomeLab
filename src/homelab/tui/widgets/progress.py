from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class OperationProgress:
    current: str = ""
    completed: int = 0
    total: int = 0
    cancelled: bool = False

    @property
    def percent(self) -> int:
        return 0 if self.total <= 0 else min(100, int(self.completed / self.total * 100))
