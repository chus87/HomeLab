from __future__ import annotations

import getpass
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from .errors import CancelledError, ValidationError


@dataclass(frozen=True, slots=True)
class PromptOption:
    value: str
    label: str
    description: str = ""


class PromptPort(Protocol):
    def confirm(self, question: str, default: bool = False) -> bool: ...

    def text(self, question: str, default: str = "") -> str: ...

    def secret(self, question: str) -> str: ...

    def select(self, question: str, options: Sequence[PromptOption], default: str = "") -> str: ...


@dataclass(slots=True)
class ConsolePrompt:
    input_func: Callable[[str], str] = input
    secret_func: Callable[[str], str] = getpass.getpass

    def confirm(self, question: str, default: bool = False) -> bool:
        suffix = "[S/n]" if default else "[s/N]"
        answer = self.input_func(f"{question} {suffix}: ").strip().lower()
        if not answer:
            return default
        return answer in {"s", "si", "sí", "y", "yes"}

    def text(self, question: str, default: str = "") -> str:
        label = f"{question} [{default}]" if default else question
        value = self.input_func(label + ": ").strip()
        return value or default

    def secret(self, question: str) -> str:
        return self.secret_func(question + ": ").strip()

    def select(self, question: str, options: Sequence[PromptOption], default: str = "") -> str:
        if not options:
            raise ValidationError("No hay ninguna opción disponible para elegir")
        by_value = {option.value: option for option in options}
        while True:
            print(question)
            for index, option in enumerate(options, start=1):
                detail = f" — {option.description}" if option.description else ""
                print(f"  {index}) {option.label}{detail}")
            raw = self.text("Opción", default)
            if raw in by_value:
                return raw
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                return options[int(raw) - 1].value
            print("No he entendido esa opción. Opción no válida; prueba con el número o el nombre mostrado.", file=sys.stderr)


@dataclass(frozen=True, slots=True)
class NonInteractivePrompt:
    assume_yes: bool = False

    def confirm(self, _question: str, default: bool = False) -> bool:
        return True if self.assume_yes else default

    def text(self, _question: str, default: str = "") -> str:
        return default

    def secret(self, question: str) -> str:
        raise CancelledError(f"Necesito pedir un dato secreto, pero este modo no permite preguntas: {question}")

    def select(self, _question: str, options: Sequence[PromptOption], default: str = "") -> str:
        if default:
            return default
        if not options:
            raise ValidationError("No hay ninguna opción disponible para elegir")
        return options[0].value


@dataclass(slots=True)
class ScriptedPrompt:
    answers: list[str | bool] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    def _next(self, question: str) -> str | bool:
        self.questions.append(question)
        if not self.answers:
            raise AssertionError(f"No queda una respuesta simulada para: {question}")
        return self.answers.pop(0)

    def confirm(self, question: str, default: bool = False) -> bool:
        answer = self._next(question)
        if isinstance(answer, bool):
            return answer
        normalized = answer.strip().lower()
        if not normalized:
            return default
        return normalized in {"s", "si", "sí", "y", "yes", "true", "1"}

    def text(self, question: str, default: str = "") -> str:
        answer = self._next(question)
        if isinstance(answer, bool):
            return "true" if answer else "false"
        return answer or default

    def secret(self, question: str) -> str:
        answer = self._next(question)
        return str(answer)

    def select(self, question: str, options: Sequence[PromptOption], default: str = "") -> str:
        answer = self.text(question, default)
        allowed = {option.value for option in options}
        if answer not in allowed:
            raise ValidationError(f"Opción simulada no válida para {question}: {answer}")
        return answer


def default_prompt(*, non_interactive: bool, assume_yes: bool = False) -> PromptPort:
    """Select the input adapter once at the composition boundary."""
    if non_interactive or not sys.stdin.isatty():
        return NonInteractivePrompt(assume_yes=assume_yes)
    return ConsolePrompt(input_func=input, secret_func=getpass.getpass)
