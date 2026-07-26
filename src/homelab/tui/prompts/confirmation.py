from __future__ import annotations

from dataclasses import dataclass

from ...errors import CancelledError


@dataclass(frozen=True, slots=True)
class ConfirmationRequest:
    question: str
    destructive: bool = False

    def require(self, confirmed: bool) -> None:
        if not confirmed:
            raise CancelledError(f"Acción cancelada: {self.question}")
