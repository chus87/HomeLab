from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from . import exit_codes
from .types import JsonObject


class ErrorCode(StrEnum):
    OPERATION_FAILED = "OPERATION_FAILED"
    INVALID_CONFIGURATION = "INVALID_CONFIGURATION"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    MISSING_DEPENDENCY = "MISSING_DEPENDENCY"
    CONFLICT = "CONFLICT"
    CANCELLED = "CANCELLED"
    LOCKED = "LOCKED"
    NAS_UNAVAILABLE = "NAS_UNAVAILABLE"
    DOCKER_ERROR = "DOCKER_ERROR"
    HEALTHCHECK_FAILED = "HEALTHCHECK_FAILED"
    BACKUP_FAILED = "BACKUP_FAILED"
    RESTORE_FAILED = "RESTORE_FAILED"
    ROLLBACK_FAILED = "ROLLBACK_FAILED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


@dataclass(slots=True)
class HomelabError(Exception):
    message: str
    exit_code: int = exit_codes.OPERATIONAL_ERROR
    retryable: bool = False
    code: ErrorCode = ErrorCode.OPERATION_FAILED
    cause: str | None = None
    app_id: str | None = None
    operation: str | None = None
    phase: str | None = None
    hint: str | None = None
    suggested_command: str | None = None
    secondary_errors: tuple[str, ...] = field(default_factory=tuple)

    def __str__(self) -> str:
        return self.message

    def to_mapping(self) -> JsonObject:
        data: JsonObject = {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
        }
        optional = {
            "cause": self.cause,
            "app_id": self.app_id,
            "operation": self.operation,
            "phase": self.phase,
            "hint": self.hint,
            "suggested_command": self.suggested_command,
        }
        for key, value in optional.items():
            if value:
                data[key] = value
        if self.secondary_errors:
            data["secondary_errors"] = list(self.secondary_errors)
        return data


class ConfigurationError(HomelabError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(
            message,
            exit_codes.INVALID_CONFIG,
            code=ErrorCode.INVALID_CONFIGURATION,
            hint="Revisa la configuración y ejecuta `homelab config validate`.",
            suggested_command="homelab config validate",
            **details,
        )


class ValidationError(ConfigurationError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message, **details)
        self.code = ErrorCode.VALIDATION_FAILED


class MissingDependencyError(HomelabError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message, exit_codes.MISSING_DEPENDENCY, code=ErrorCode.MISSING_DEPENDENCY, **details)


class ConflictError(HomelabError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message, exit_codes.CONFLICT, code=ErrorCode.CONFLICT, **details)


class CancelledError(HomelabError):
    def __init__(self, message: str = "Operación cancelada", **details: object) -> None:
        super().__init__(message, exit_codes.CANCELLED, code=ErrorCode.CANCELLED, **details)


class LockError(HomelabError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(
            message,
            exit_codes.LOCKED,
            retryable=True,
            code=ErrorCode.LOCKED,
            hint="Espera a que termine la operación activa o revisa el bloqueo.",
            **details,
        )


class CommandError(HomelabError):
    def __init__(self, message: str, *, retryable: bool = False, **details: object) -> None:
        super().__init__(
            message,
            exit_codes.OPERATIONAL_ERROR,
            retryable=retryable,
            code=ErrorCode.OPERATION_FAILED,
            **details,
        )


class NasUnavailableError(HomelabError):
    def __init__(self, message: str = "El NAS no está disponible", **details: object) -> None:
        super().__init__(
            message,
            exit_codes.OPERATIONAL_ERROR,
            retryable=True,
            code=ErrorCode.NAS_UNAVAILABLE,
            hint="Comprueba el montaje y ejecuta `homelab doctor`.",
            suggested_command="homelab doctor",
            **details,
        )


class DockerError(CommandError):
    def __init__(self, message: str, *, retryable: bool = False, **details: object) -> None:
        super().__init__(message, retryable=retryable, **details)
        self.code = ErrorCode.DOCKER_ERROR


class HealthcheckError(HomelabError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message, code=ErrorCode.HEALTHCHECK_FAILED, **details)


class BackupError(HomelabError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message, code=ErrorCode.BACKUP_FAILED, **details)


class RestoreError(HomelabError):
    def __init__(self, message: str, **details: object) -> None:
        super().__init__(message, code=ErrorCode.RESTORE_FAILED, **details)


class RollbackError(HomelabError):
    def __init__(
        self,
        message: str,
        *,
        primary_error: BaseException | None = None,
        rollback_error: BaseException | None = None,
        **details: object,
    ) -> None:
        secondary = (f"{type(rollback_error).__name__}: {rollback_error}",) if rollback_error else ()
        super().__init__(
            message,
            exit_codes.ROLLBACK_FAILED,
            code=ErrorCode.ROLLBACK_FAILED,
            cause=(f"{type(primary_error).__name__}: {primary_error}" if primary_error else None),
            secondary_errors=secondary,
            **details,
        )
        self.primary_error = primary_error
        self.rollback_error = rollback_error
