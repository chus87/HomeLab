from __future__ import annotations

import argparse
import json
from pathlib import Path

from .autocomplete import generate_completion
from .commands.catalog import cmd_apps, cmd_catalog, cmd_versions
from .commands.configuration import cmd_config, cmd_storage
from .commands.interactive import cmd_guided, main_menu
from .commands.import_compose import cmd_import_compose, cmd_refresh_compose
from .commands.lifecycle import (
    cmd_apply,
    cmd_backup,
    cmd_doctor,
    cmd_domains,
    cmd_internal,
    cmd_operations,
    cmd_plan,
    cmd_pull,
    cmd_restore,
    cmd_self,
    cmd_start,
    cmd_status,
    cmd_stop,
    cmd_timers,
)
from .command_registry import command_spec
from .errors import ErrorCode, HomelabError, ValidationError
from .integrations import DuckDnsClient
from .runtime import Runtime
from .tui import run_tui
from .ui import Ui


def _print_completion(runtime: Runtime, shell: str) -> int:
    script = generate_completion(shell)
    if runtime.context.output_json or runtime.context.output_json_lines:
        runtime.ui.json({"shell": shell, "script": script})
    else:
        runtime.ui.print(script.rstrip("\n"))
    return 0


def _run_system_script(runtime: Runtime, relative_path: str) -> int:
    result = runtime.runner.run(
        [str(runtime.context.source_root / relative_path)],
        capture=runtime.context.output_json or runtime.context.output_json_lines,
        timeout=3600,
    )
    if runtime.context.output_json or runtime.context.output_json_lines:
        runtime.ui.json(
            {
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "duration": result.duration,
            }
        )
    return result.returncode


def _run_tui(runtime: Runtime) -> int:
    if runtime.context.output_json or runtime.context.output_json_lines:
        raise ValidationError("La TUI no admite salida JSON; ejecútala sin --json ni --json-lines")
    return run_tui(runtime)


def dispatch(runtime: Runtime, args: argparse.Namespace) -> int:
    command = getattr(args, "command_spec_name", None) or args.command or "menu"
    spec = command_spec(command)
    if spec is None:
        raise RuntimeError(f"Comando no registrado: {command}")
    handlers = {
        "menu": lambda: main_menu(runtime),
        "guided": lambda: cmd_guided(runtime, args),
        "status": lambda: cmd_status(runtime, args),
        "doctor": lambda: cmd_doctor(runtime, args),
        "plan": lambda: cmd_plan(runtime, args),
        "apply": lambda: cmd_apply(runtime, args),
        "apps": lambda: cmd_apps(runtime, args),
        "versions": lambda: cmd_versions(runtime, args),
        "storage": lambda: cmd_storage(runtime, args),
        "domains": lambda: cmd_domains(runtime, args),
        "pull": lambda: cmd_pull(runtime, args),
        "start": lambda: cmd_start(runtime, args),
        "stop": lambda: cmd_stop(runtime, args),
        "backup": lambda: cmd_backup(runtime, args),
        "restore": lambda: cmd_restore(runtime, args),
        "timers": lambda: cmd_timers(runtime, args),
        "operations": lambda: cmd_operations(runtime, args),
        "config": lambda: cmd_config(runtime, args),
        "catalog": lambda: cmd_catalog(runtime, args),
        "self": lambda: cmd_self(runtime, args),
        "tui": lambda: _run_tui(runtime),
        "autocomplete": lambda: _print_completion(runtime, args.shell),
        "import-compose": lambda: cmd_import_compose(runtime, args),
        "refresh-compose": lambda: cmd_refresh_compose(runtime, args),
        "ip": lambda: _run_system_script(runtime, "system/configure-ip.sh"),
        "nas": lambda: _run_system_script(runtime, "system/mount-nas.sh"),
        "internal": lambda: cmd_internal(runtime, args),
    }
    handler = handlers.get(spec.handler_name)
    if handler is None:
        raise RuntimeError(f"Comando sin handler: {command}")
    return int(handler())


def internal_duckdns(args: argparse.Namespace, ui: Ui) -> int:
    try:
        config_path = Path(args.config) if args.config else Path("/root/.config/homelab/config.json")
        data = json.loads(config_path.read_text(encoding="utf-8"))
        base = str(data.get("duckdns", {}).get("base_domain", ""))
        if base:
            DuckDnsClient(Path("/etc/homelab/secrets/duckdns-token")).update(base)
        ui.finalize_success(command="internal", exit_code=0)
        return 0
    except (OSError, ValueError, HomelabError) as exc:
        error = exc if isinstance(exc, HomelabError) else HomelabError(str(exc), code=ErrorCode.INTERNAL_ERROR)
        ui.error(str(error))
        ui.finalize_error(error, command="internal")
        return error.exit_code
