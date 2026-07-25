from __future__ import annotations

from dataclasses import dataclass

from . import exit_codes


@dataclass(slots=True)
class HomelabError(Exception):
    message: str
    exit_code: int = exit_codes.OPERATIONAL_ERROR
    retryable: bool = False

    def __str__(self) -> str:
        return self.message


class ConfigurationError(HomelabError):
    def __init__(self, message: str) -> None:
        super().__init__(message, exit_codes.INVALID_CONFIG)


class ValidationError(ConfigurationError):
    pass


class MissingDependencyError(HomelabError):
    def __init__(self, message: str) -> None:
        super().__init__(message, exit_codes.MISSING_DEPENDENCY)


class ConflictError(HomelabError):
    def __init__(self, message: str) -> None:
        super().__init__(message, exit_codes.CONFLICT)


class CancelledError(HomelabError):
    def __init__(self, message: str = "Operación cancelada") -> None:
        super().__init__(message, exit_codes.CANCELLED)


class LockError(HomelabError):
    def __init__(self, message: str) -> None:
        super().__init__(message, exit_codes.LOCKED, retryable=True)


class CommandError(HomelabError):
    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message, exit_codes.OPERATIONAL_ERROR, retryable=retryable)


class NasUnavailableError(HomelabError):
    def __init__(self, message: str = "El NAS no está disponible") -> None:
        super().__init__(message, exit_codes.OPERATIONAL_ERROR, retryable=True)


class DockerError(CommandError):
    pass


class HealthcheckError(HomelabError):
    pass


class BackupError(HomelabError):
    pass


class RestoreError(HomelabError):
    pass


class RollbackError(HomelabError):
    def __init__(
        self,
        message: str,
        *,
        primary_error: BaseException | None = None,
        rollback_error: BaseException | None = None,
    ) -> None:
        super().__init__(message, exit_codes.ROLLBACK_FAILED)
        self.primary_error = primary_error
        self.rollback_error = rollback_error
