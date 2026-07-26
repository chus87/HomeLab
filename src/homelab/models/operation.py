from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

from ..types import JsonObject, ReadonlyJsonObject

OperationStatus = Literal[
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "partially_succeeded",
    "rolled_back",
]
StepStatus = Literal["running", "succeeded", "failed", "skipped"]


@dataclass(frozen=True, slots=True)
class OperationRecord:
    operation_id: str
    command: str
    status: OperationStatus
    started_at: str
    finished_at: str | None = None
    current_app: str | None = None
    current_step: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    rollback_status: str | None = None
    parent_operation_id: str | None = None
    retry_of: str | None = None
    plan: ReadonlyJsonObject | None = None
    preconditions: ReadonlyJsonObject | None = None

    @classmethod
    def from_mapping(cls, value: ReadonlyJsonObject) -> "OperationRecord":
        def decoded(name: str) -> ReadonlyJsonObject | None:
            raw = value.get(name)
            if not raw:
                return None
            if isinstance(raw, Mapping):
                return raw
            try:
                loaded = json.loads(str(raw))
            except (TypeError, ValueError):
                return None
            return loaded if isinstance(loaded, Mapping) else None

        return cls(
            operation_id=str(value.get("operation_id", "")),
            command=str(value.get("command", "")),
            status=cast(OperationStatus, str(value.get("status", ""))),
            started_at=str(value.get("started_at", "")),
            finished_at=str(value["finished_at"]) if value.get("finished_at") else None,
            current_app=str(value["current_app"]) if value.get("current_app") else None,
            current_step=str(value["current_step"]) if value.get("current_step") else None,
            error_type=str(value["error_type"]) if value.get("error_type") else None,
            error_message=str(value["error_message"]) if value.get("error_message") else None,
            rollback_status=str(value["rollback_status"]) if value.get("rollback_status") else None,
            parent_operation_id=str(value["parent_operation_id"]) if value.get("parent_operation_id") else None,
            retry_of=str(value["retry_of"]) if value.get("retry_of") else None,
            plan=decoded("plan_json"),
            preconditions=decoded("preconditions_json"),
        )

    def as_dict(self) -> JsonObject:
        return {
            "operation_id": self.operation_id,
            "command": self.command,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "current_app": self.current_app,
            "current_step": self.current_step,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "rollback_status": self.rollback_status,
            "parent_operation_id": self.parent_operation_id,
            "retry_of": self.retry_of,
            "plan": dict(self.plan) if self.plan else None,
            "preconditions": dict(self.preconditions) if self.preconditions else None,
        }


@dataclass(frozen=True, slots=True)
class OperationStep:
    operation_id: str
    app_id: str
    step: str
    status: StepStatus
    detail: str
    started_at: str
    finished_at: str | None = None

    @classmethod
    def from_mapping(cls, value: ReadonlyJsonObject) -> "OperationStep":
        return cls(
            operation_id=str(value.get("operation_id", "")),
            app_id=str(value.get("app_id", "")),
            step=str(value.get("step", "")),
            status=cast(StepStatus, str(value.get("status", ""))),
            detail=str(value.get("detail", "")),
            started_at=str(value.get("started_at", "")),
            finished_at=str(value["finished_at"]) if value.get("finished_at") else None,
        )

    def as_dict(self) -> JsonObject:
        return {
            "operation_id": self.operation_id,
            "app_id": self.app_id,
            "step": self.step,
            "status": self.status,
            "detail": self.detail,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }
