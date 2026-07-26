from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..doctor import Doctor, Finding


@dataclass(frozen=True, slots=True)
class DoctorRequest:
    preflight: bool = False


@dataclass(frozen=True, slots=True)
class DoctorResult:
    exit_code: int
    findings: tuple[Finding, ...]

    @property
    def errors(self) -> int:
        return sum(item.level == "error" for item in self.findings)

    @property
    def warnings(self) -> int:
        return sum(item.level == "warning" for item in self.findings)


class DoctorUseCase:
    def __init__(self, doctor_factory: Callable[[], Doctor]) -> None:
        self.doctor_factory = doctor_factory

    def execute(self, request: DoctorRequest = DoctorRequest()) -> DoctorResult:
        code, findings = self.doctor_factory().run(preflight=request.preflight)
        return DoctorResult(code, tuple(findings))
