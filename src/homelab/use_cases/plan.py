from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import jsonschema

from ..config import atomic_write_json
from ..errors import ValidationError
from ..models import ExecutionPlan
from ..planning import Planner
from ..types import JsonObject


@dataclass(frozen=True, slots=True)
class PlanRequest:
    save_to: Path | None = None


@dataclass(frozen=True, slots=True)
class PlanResult:
    plan: ExecutionPlan
    data: JsonObject
    saved_to: Path | None = None


class PlanUseCase:
    def __init__(self, planner: Planner) -> None:
        self.planner = planner

    def execute(self, request: PlanRequest) -> PlanResult:
        plan = self.planner.build()
        data = cast(JsonObject, self.planner.as_dict(plan))
        if request.save_to is not None:
            atomic_write_json(request.save_to, data)
        return PlanResult(plan=plan, data=data, saved_to=request.save_to)


def load_saved_plan(path: Path, schema_path: Path) -> ExecutionPlan:
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"No se puede leer el plan {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValidationError("El plan guardado debe contener un objeto JSON")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator(schema).validate(loaded)
    except jsonschema.ValidationError as exc:
        raise ValidationError(f"Plan guardado inválido: {exc.message}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"No se puede validar el plan guardado: {exc}") from exc
    plan = ExecutionPlan.from_mapping(loaded)
    if not plan.applications or plan.preconditions is None:
        raise ValidationError("El plan guardado no contiene aplicaciones o precondiciones")
    return plan
