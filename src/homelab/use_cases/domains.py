from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass

from ..operations.domains import DomainManager


@dataclass(frozen=True, slots=True)
class DomainsResult:
    applied: bool


class DomainsUseCase:
    def __init__(
        self,
        manager_factory: Callable[[], DomainManager],
        maintenance: Callable[[float], AbstractContextManager[object]],
        is_proxy_installed: Callable[[], bool],
    ) -> None:
        self.manager_factory = manager_factory
        self.maintenance = maintenance
        self.is_proxy_installed = is_proxy_installed

    def execute(self) -> DomainsResult:
        if not self.is_proxy_installed():
            return DomainsResult(applied=False)
        with self.maintenance(3600):
            self.manager_factory().apply()
        return DomainsResult(applied=True)
