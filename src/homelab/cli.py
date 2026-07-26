from __future__ import annotations

import io
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from collections.abc import Sequence

from .cli_dispatch import dispatch, internal_duckdns
from .cli_parser import ArgumentParsingError, build_parser
from .command_registry import command_spec
from .commands.common import source_root
from .commands.development import run_development_command
from .context import AppContext
from .errors import ConflictError, ErrorCode, HomelabError
from .runtime import Runtime
from .ui import Ui

__all__ = ["dispatch", "main"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except ArgumentParsingError as exc:
        values = tuple(argv) if argv is not None else tuple(sys.argv[1:])
        structured = "--json" in values
        json_lines = "--json-lines" in values
        ui = Ui(json_output=structured, json_lines=json_lines, defer_structured=True)
        if structured or json_lines:
            ui.finalize_error(exc, command="argumentos")
        else:
            parser.print_usage(sys.stderr)
            print(f"homelab: error: {exc}", file=sys.stderr)
        return exc.exit_code
    canonical_command = getattr(args, "command_spec_name", None) or args.command
    if canonical_command is None:
        if args.json or args.json_lines:
            ui = Ui(json_output=args.json, json_lines=args.json_lines, defer_structured=True)
            ui.json({"help": parser.format_help()})
            ui.finalize_success(command="help", exit_code=0)
            return 0
        if args.non_interactive or not sys.stdin.isatty():
            parser.print_help()
            return 0
        canonical_command = "menu"
        args.command = "menu"
        args.command_spec_name = "menu"

    context = AppContext.build(
        source_root(),
        config_override=args.config,
        dry_run=args.dry_run,
        non_interactive=args.non_interactive,
        assume_yes=args.yes,
        output_json=args.json,
        output_json_lines=args.json_lines,
        allow_insecure_permissions=args.allow_insecure_permissions,
        verbose=args.verbose,
    )
    ui = Ui(
        json_output=context.output_json,
        json_lines=context.output_json_lines,
        defer_structured=True,
    )
    root_internal = os.geteuid() == 0 and canonical_command == "internal"
    spec = command_spec(canonical_command)
    if os.geteuid() == 0 and not root_internal and spec is not None and spec.modifies_system:
        error = ConflictError(
            "Ejecuta los comandos que modifican el sistema como usuario normal, sin sudo.",
            hint="El programa solicitará privilegios únicamente para los pasos que los necesiten.",
        )
        ui.error(str(error))
        ui.finalize_error(error, command=canonical_command)
        return error.exit_code
    if root_internal and args.internal_action == "duckdns-update":
        return internal_duckdns(args, ui)

    runtime: Runtime | None = None
    try:
        if canonical_command in {"validate", "validate-app", "test-app", "scaffold", "docs"}:
            if context.output_json or context.output_json_lines:
                stdout_buffer = io.StringIO()
                stderr_buffer = io.StringIO()
                with redirect_stdout(stdout_buffer), redirect_stderr(stderr_buffer):
                    code = run_development_command(context, canonical_command, args)
                ui.json(
                    {
                        "returncode": code,
                        "stdout": stdout_buffer.getvalue(),
                        "stderr": stderr_buffer.getvalue(),
                    }
                )
            else:
                code = run_development_command(context, canonical_command, args)
        else:
            runtime = Runtime(context, ui)
            code = dispatch(runtime, args)
        ui.finalize_success(command=canonical_command, exit_code=code)
        return code
    except HomelabError as exc:
        ui.error(str(exc))
        ui.finalize_error(exc, command=canonical_command)
        return exc.exit_code
    except KeyboardInterrupt:
        error = HomelabError(
            "Operación interrumpida",
            exit_code=6,
            retryable=True,
            code=ErrorCode.CANCELLED,
            hint="Puedes reanudarla con `homelab operations resume latest` cuando sea seguro.",
            suggested_command="homelab operations resume latest",
        )
        ui.error(str(error))
        ui.finalize_error(error, command=canonical_command)
        return error.exit_code
    except Exception as exc:
        error = HomelabError(
            f"Error no controlado: {type(exc).__name__}: {exc}",
            code=ErrorCode.INTERNAL_ERROR,
            cause=f"{type(exc).__name__}: {exc}",
            hint="Ejecuta `homelab doctor` y revisa los logs.",
            suggested_command="homelab doctor",
        )
        ui.error(str(error))
        ui.finalize_error(error, command=canonical_command)
        return error.exit_code
    finally:
        if runtime is not None:
            runtime.close()
