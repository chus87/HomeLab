from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from .cli_parser import build_parser
from .commands.catalog import cmd_apps, cmd_catalog, cmd_versions
from .commands.common import source_root
from .commands.configuration import cmd_config, cmd_storage
from .commands.development import run_development_command
from .commands.interactive import cmd_guided, main_menu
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
    cmd_stop,
    cmd_timers,
)
from .context import AppContext
from .errors import HomelabError
from .integrations import DuckDnsClient
from .runtime import Runtime
from .ui import Ui

__all__ = ["Runtime", "cmd_apps", "dispatch", "main", "source_root"]


def dispatch(runtime: Runtime, args: argparse.Namespace) -> int:
    command = args.command or "menu"
    handlers = {
        "menu": lambda: main_menu(runtime),
        "guided": lambda: cmd_guided(runtime, args),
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
        "doctor": lambda: cmd_doctor(runtime, args),
        "status": lambda: cmd_doctor(runtime, args),
        "timers": lambda: cmd_timers(runtime, args),
        "operations": lambda: cmd_operations(runtime, args),
        "config": lambda: cmd_config(runtime, args),
        "catalog": lambda: cmd_catalog(runtime, args),
        "self": lambda: cmd_self(runtime, args),
        "install-self": lambda: cmd_self(runtime, argparse.Namespace(self_action="install", keep=3)),
        "ip": lambda: runtime.runner.run(
            [str(runtime.context.source_root / "system/configure-ip.sh")],
            capture=False,
            timeout=3600,
        ).returncode,
        "nas": lambda: runtime.runner.run(
            [str(runtime.context.source_root / "system/mount-nas.sh")],
            capture=False,
            timeout=3600,
        ).returncode,
        "internal": lambda: cmd_internal(runtime, args),
        "legacy": lambda: runtime.runner.run(
            [str(runtime.context.source_root / "compat/v31/homelab-legacy.sh"), *args.legacy_args],
            capture=False,
            check=False,
        ).returncode,
    }
    handler = handlers.get(command)
    if handler is None:
        raise RuntimeError(f"Comando sin handler: {command}")
    return int(handler())


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = source_root()
    context = AppContext.build(
        root,
        config_override=args.config,
        dry_run=args.dry_run,
        non_interactive=args.non_interactive,
        assume_yes=args.yes,
        output_json=args.json,
        allow_insecure_permissions=args.allow_insecure_permissions,
        verbose=args.verbose,
    )
    root_duckdns = (
        os.geteuid() == 0
        and args.command == "internal"
        and args.internal_action == "duckdns-update"
    )
    if os.geteuid() == 0 and not root_duckdns:
        print("Ejecuta homelab como usuario normal, sin sudo.", file=sys.stderr)
        return 1
    ui = Ui(json_output=context.output_json)
    if root_duckdns:
        try:
            config_path = Path(args.config) if args.config else Path("/root/.config/homelab/config.json")
            data = json.loads(config_path.read_text(encoding="utf-8"))
            base = str(data.get("duckdns", {}).get("base_domain", ""))
            if base:
                DuckDnsClient(Path("/etc/homelab/secrets/duckdns-token")).update(base)
            return 0
        except Exception as exc:
            ui.error(str(exc))
            return 1
    development = {"validate", "validate-app", "test-app", "scaffold", "docs"}
    try:
        if args.command in development:
            return run_development_command(context, args.command, args)
        runtime = Runtime(context, ui)
        try:
            return dispatch(runtime, args)
        finally:
            runtime.close()
    except HomelabError as exc:
        ui.error(str(exc))
        return exc.exit_code
    except KeyboardInterrupt:
        ui.error("Operación interrumpida")
        return 6
    except Exception as exc:
        ui.error(f"Error no controlado: {type(exc).__name__}: {exc}")
        return 1
