from __future__ import annotations

import argparse
import shutil
import sys

from ..context import AppContext
from ..errors import ValidationError
from ..runner import CommandRunner


def run_development_command(context: AppContext, command: str, args: argparse.Namespace) -> int:
    runner = CommandRunner(dry_run=context.dry_run)
    root = context.source_root
    if command == "validate":
        result = runner.run([str(root / "tests/validate.sh"), args.suite], capture=False, check=False, timeout=7200)
        return result.returncode
    if command == "validate-app":
        return runner.run([sys.executable, str(root / "tools/validate.py"), "--app", args.app_id], capture=False, check=False).returncode
    if command == "test-app":
        return runner.run([str(root / "tests/test-app.sh"), args.app_id, args.mode], capture=False, check=False, timeout=1800).returncode
    if command == "docs":
        runner.run([sys.executable, str(root / "tools/generate_docs.py")], capture=False)
        return 0
    if command == "scaffold":
        target = root / "apps" / args.app_id
        if target.exists():
            raise ValidationError(f"Ya existe {target}")
        template = root / "templates/apps" / args.template
        if not template.is_dir():
            raise ValidationError(f"Plantilla desconocida: {args.template}")
        shutil.copytree(template, target)
        try:
            command_line = [
                sys.executable,
                str(root / "tools/scaffold.py"),
                str(target),
                args.app_id,
            ]
            options = (
                ("name", args.name),
                ("description", args.description),
                ("category", args.category),
                ("homepage", args.homepage),
                ("image", args.image),
                ("repository", args.repository),
                ("provider", args.provider),
                ("recommended", args.recommended),
            )
            for key, value in options:
                if value is not None:
                    command_line += [f"--{key}", str(value)]
            if args.port is not None:
                command_line += ["--port", str(args.port)]
            runner.run(command_line)
            for hook in (target / "hooks").glob("*.sh"):
                hook.chmod(0o755)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return 0
    raise ValidationError(f"Comando de desarrollo desconocido: {command}")
