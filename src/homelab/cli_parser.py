from __future__ import annotations

import argparse

from . import __version__
from .command_registry import command_specs, grouped_commands
from .errors import ErrorCode, HomelabError


class ArgumentParsingError(HomelabError):
    pass


class HomelabArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ArgumentParsingError(
            f"Argumentos no válidos: {message}",
            exit_code=2,
            code=ErrorCode.VALIDATION_FAILED,
            hint=f"Consulta `{self.prog} --help`.",
            suggested_command=f"{self.prog} --help",
        )

    def format_help(self) -> str:
        base = super().format_help().rstrip()
        if self.prog != "homelab":
            return base + "\n"
        lines = [base, "", "Comandos por categoría:"]
        for category, specs in grouped_commands().items():
            lines.append(f"\n  {category.value.upper()}")
            width = max(len(spec.name) for spec in specs)
            for spec in specs:
                flags: list[str] = []
                if spec.modifies_system:
                    flags.append("modifica")
                if spec.requires_root:
                    flags.append("privilegios")
                suffix = f" [{', '.join(flags)}]" if flags else ""
                lines.append(f"    {spec.name.ljust(width)}  {spec.description}{suffix}")
        lines.extend(
            (
                "",
                "Consulta `homelab COMANDO --help` para argumentos, valores predeterminados y ejemplos.",
                "Los comandos de lectura, ayuda, validación y diagnóstico no exigen root.",
            )
        )
        return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = HomelabArgumentParser(
        prog="homelab",
        description="Instalador modular de aplicaciones domésticas",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--config", help="Ruta alternativa de configuración")
    parser.add_argument("--non-interactive", action="store_true", help="Desactiva preguntas")
    parser.add_argument("--yes", "-y", action="store_true", help="Confirma acciones compatibles")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="Emite una única respuesta JSON estable")
    output.add_argument("--json-lines", action="store_true", help="Emite eventos JSON Lines")
    parser.add_argument("--dry-run", action="store_true", help="Simula cambios compatibles")
    parser.add_argument("--allow-insecure-permissions", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", metavar="COMANDO", parser_class=HomelabArgumentParser)
    for spec in command_specs(include_hidden=True):
        command = subparsers.add_parser(
            spec.name,
            aliases=list(spec.aliases),
            help=argparse.SUPPRESS if spec.hidden else spec.description,
            description=spec.description,
            formatter_class=argparse.ArgumentDefaultsHelpFormatter,
            epilog=(
                "Ejemplos:\n  " + "\n  ".join(spec.examples)
                if spec.examples
                else None
            ),
        )
        command.set_defaults(command_spec_name=spec.name)
        spec.configure_parser(command)
    return parser
