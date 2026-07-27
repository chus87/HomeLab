from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ImportPerformanceBudget:
    small_services: int = 20
    small_seconds: float = 0.75
    large_services: int = 100
    large_seconds: float = 3.0
    cli_start_seconds: float = 0.75

    def limit_for(self, services: int) -> float:
        if services <= self.small_services:
            return self.small_seconds
        return self.large_seconds
