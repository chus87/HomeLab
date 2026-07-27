from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Protocol
from dataclasses import dataclass
from enum import StrEnum

from ..types import JsonValue


class DecisionAction(StrEnum):
    PRESERVE = "preserve"
    REMOVE = "remove"
    REMAP = "remap"
    PROVIDE_FILES = "provide_files"
    MANUAL = "manual"
    CANCEL = "cancel"


@dataclass(frozen=True, slots=True)
class RiskDecision:
    code: str
    service: str
    field: str
    action: DecisionAction
    fingerprint: str
    reason: str = ""

    def key(self) -> str:
        return f"{self.code}:{self.service}:{self.field}"

    def to_mapping(self) -> dict[str, JsonValue]:
        return {
            "code": self.code,
            "service": self.service,
            "field": self.field,
            "action": self.action.value,
            "fingerprint": self.fingerprint,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class RuleContext:
    service: str
    field: str
    value: JsonValue

    @property
    def fingerprint(self) -> str:
        raw = json.dumps(self.value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class RuleResult:
    code: str
    title: str
    explanation: str
    actions: tuple[DecisionAction, ...]
    recommended: DecisionAction
    context: RuleContext
    fatal: bool = False


class ComposeRule(Protocol):
    code: str

    def evaluate(self, context: RuleContext) -> RuleResult | None: ...


@dataclass(frozen=True, slots=True)
class FieldPresenceRule:
    code: str
    title: str
    explanation: str
    actions: tuple[DecisionAction, ...]
    recommended: DecisionAction
    fatal: bool = False

    def evaluate(self, context: RuleContext) -> RuleResult | None:
        if context.value in (None, False, "", [], {}):
            return None
        return RuleResult(
            code=self.code,
            title=self.title,
            explanation=self.explanation,
            actions=self.actions,
            recommended=self.recommended,
            context=context,
            fatal=self.fatal,
        )


class RuleEngine:
    def __init__(self, rules: dict[str, tuple[ComposeRule, ...]]) -> None:
        self.rules = rules

    def evaluate(self, service: str, values: dict[str, JsonValue]) -> tuple[RuleResult, ...]:
        results: list[RuleResult] = []
        for field, rules in self.rules.items():
            context = RuleContext(service, field, values.get(field))
            for rule in rules:
                result = rule.evaluate(context)
                if result is not None:
                    results.append(result)
        return tuple(results)


def default_rule_engine() -> RuleEngine:
    advanced = (DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.MANUAL, DecisionAction.CANCEL)
    remappable = (DecisionAction.REMAP, DecisionAction.PRESERVE, DecisionAction.REMOVE, DecisionAction.CANCEL)
    file_actions = (DecisionAction.PROVIDE_FILES, DecisionAction.REMOVE, DecisionAction.MANUAL, DecisionAction.CANCEL)
    definitions: dict[str, tuple[ComposeRule, ...]] = {
        "privileged": (FieldPresenceRule("PRIVILEGED_CONTAINER", "El contenedor solicita modo privilegiado", "Tendrá acceso muy amplio al servidor.", advanced, DecisionAction.REMOVE),),
        "devices": (FieldPresenceRule("DEVICE_ACCESS", "La aplicación solicita dispositivos", "Puede ser legítimo para cámaras, aceleradores o domótica, pero debe autorizarse expresamente.", advanced, DecisionAction.MANUAL),),
        "gpus": (FieldPresenceRule("GPU_ACCESS", "La aplicación solicita GPU", "Se conservará únicamente si eliges el perfil de hardware correcto.", advanced, DecisionAction.MANUAL),),
        "use_api_socket": (FieldPresenceRule("ENGINE_API_ACCESS", "La aplicación solicita la API del motor", "Este permiso permite administrar otros contenedores.", advanced, DecisionAction.REMOVE),),
        "build": (FieldPresenceRule("BUILD_CONTEXT", "La aplicación necesita construir una imagen", "Se necesitan el contexto, Dockerfile y .dockerignore para estudiarlos.", file_actions, DecisionAction.PROVIDE_FILES),),
        "env_file": (FieldPresenceRule("ENV_FILES", "La aplicación utiliza ficheros de entorno", "Puedes colocar los ficheros dentro del directorio de ejecución de la aplicación.", file_actions, DecisionAction.PROVIDE_FILES),),
        "configs": (FieldPresenceRule("SERVICE_CONFIGS", "La aplicación utiliza ficheros de configuración", "NidoOps necesita que aportes y revises esos ficheros.", file_actions, DecisionAction.PROVIDE_FILES),),
        "secrets": (FieldPresenceRule("SERVICE_SECRETS", "La aplicación utiliza secretos de Compose", "Los secretos deben proporcionarse sin incorporarlos al repositorio.", file_actions, DecisionAction.PROVIDE_FILES),),
        "network_mode": (FieldPresenceRule("CUSTOM_NETWORK_MODE", "La aplicación personaliza su red", "El modo host u otros namespaces reducen el aislamiento.", advanced, DecisionAction.REMOVE),),
        "pid": (FieldPresenceRule("CUSTOM_PID_NAMESPACE", "La aplicación personaliza el espacio PID", "Puede ver procesos externos al contenedor.", advanced, DecisionAction.REMOVE),),
        "ipc": (FieldPresenceRule("CUSTOM_IPC_NAMESPACE", "La aplicación personaliza IPC", "Puede compartir memoria o recursos con el host u otros contenedores.", advanced, DecisionAction.REMOVE),),
        "volumes_from": (FieldPresenceRule("VOLUMES_FROM", "La aplicación hereda montajes", "Es preferible declarar y revisar cada montaje por separado.", remappable, DecisionAction.REMAP),),
        "oom_kill_disable": (FieldPresenceRule("OOM_KILL_DISABLED", "La aplicación impide su cierre por falta de memoria", "Puede comprometer la estabilidad del servidor.", advanced, DecisionAction.REMOVE),),
    }
    return RuleEngine(definitions)


def decisions_by_key(decisions: Iterable[RiskDecision]) -> dict[str, RiskDecision]:
    return {decision.key(): decision for decision in decisions}
