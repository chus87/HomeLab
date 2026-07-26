from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class TuiState:
    current_screen: str = "status"
    busy: bool = False
    cancelled: bool = False
    message: str = ""
    history: list[str] = field(default_factory=list)
    progress: list[str] = field(default_factory=list)
