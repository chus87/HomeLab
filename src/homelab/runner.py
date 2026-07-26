from __future__ import annotations

import os
import shlex
import subprocess
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .errors import CommandError
from .process_execution import (
    LoggerPort,
    OutputSanitizer,
    ProcessMonitor,
    ProcessRequest,
    ProcessSpawner,
    ProcessTerminator,
)


@dataclass(frozen=True, slots=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    duration: float


class CommandRunner:
    """Execute commands through small, independently testable process components."""

    def __init__(
        self,
        *,
        dry_run: bool = False,
        logger: LoggerPort | None = None,
        spawner: ProcessSpawner | None = None,
        monitor: ProcessMonitor | None = None,
    ) -> None:
        self.dry_run = dry_run
        self.logger = logger
        self.spawner = spawner or ProcessSpawner()
        self.monitor = monitor or ProcessMonitor()

    @staticmethod
    def _environment(env: Mapping[str, str] | None, *, inherit_environment: bool) -> dict[str, str]:
        return ProcessSpawner.environment(env, inherit_environment=inherit_environment)

    @staticmethod
    def _terminate_group(process: subprocess.Popen[str], grace_seconds: float = 5.0) -> None:
        ProcessTerminator.terminate(process, grace_seconds)

    def run(
        self,
        args: Sequence[str | os.PathLike[str]],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        inherit_environment: bool = True,
        timeout: float | None = None,
        check: bool = True,
        capture: bool = True,
        input_text: str | None = None,
        retries: int = 0,
        retry_codes: Iterable[int] = (),
        secret_values: Iterable[str] = (),
        terminate_grace: float = 5.0,
    ) -> CommandResult:
        command = tuple(str(item) for item in args)
        sanitizer = OutputSanitizer(tuple(str(secret) for secret in secret_values if secret))
        printable = sanitizer.sanitize(shlex.join(command))
        if self.logger:
            self.logger.debug("$ %s", printable)
        if retries < 0:
            raise ValueError("retries no puede ser negativo")
        if self.dry_run:
            return CommandResult(command, 0, "", "", 0.0)

        request = ProcessRequest(
            command=command,
            cwd=cwd,
            env=env,
            inherit_environment=inherit_environment,
            timeout=timeout,
            capture=capture,
            input_text=input_text,
            terminate_grace=terminate_grace,
        )
        attempts = retries + 1
        started = time.monotonic()
        attempt = 1
        while True:
            process = self.spawner.spawn(request)
            try:
                stdout, stderr = self.monitor.communicate(process, request)
            except subprocess.TimeoutExpired as exc:
                if attempt < attempts:
                    time.sleep(min(2**attempt, 10))
                    attempt += 1
                    continue
                raise CommandError(
                    f"Tiempo agotado ejecutando: {printable}",
                    retryable=True,
                ) from exc

            result = CommandResult(
                command,
                process.returncode,
                stdout,
                stderr,
                time.monotonic() - started,
            )
            if result.returncode != 0 and attempt < attempts and (
                not retry_codes or result.returncode in retry_codes
            ):
                time.sleep(min(2**attempt, 10))
                attempt += 1
                continue
            if check and result.returncode != 0:
                detail = sanitizer.sanitize(result.stderr.strip() or result.stdout.strip())
                if len(detail) > 1000:
                    detail = detail[-1000:]
                suffix = f": {detail}" if detail else ""
                raise CommandError(f"Falló ({result.returncode}) {printable}{suffix}")
            return result
