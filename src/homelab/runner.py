from __future__ import annotations

import os
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .errors import CommandError
from .logging import redact


@dataclass(frozen=True, slots=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    duration: float


class CommandRunner:
    """Execute external commands with bounded lifetime and secret-aware logging.

    Commands run in their own process group. On timeout or cancellation the complete
    group is terminated, preventing hooks or tools from leaving orphaned children.
    """

    def __init__(self, *, dry_run: bool = False, logger=None) -> None:
        self.dry_run = dry_run
        self.logger = logger

    @staticmethod
    def _environment(env: Mapping[str, str] | None, *, inherit_environment: bool) -> dict[str, str]:
        merged = os.environ.copy() if inherit_environment else {}
        if env:
            merged.update({str(key): str(value) for key, value in env.items()})
        return merged

    @staticmethod
    def _terminate_group(process: subprocess.Popen[str], grace_seconds: float = 5.0) -> None:
        if process.poll() is not None:
            return
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:  # pragma: no cover - Linux is the supported platform.
                process.terminate()
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=grace_seconds)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:  # pragma: no cover
                process.kill()
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:  # pragma: no cover - SIGKILL should finish it.
            pass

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
        printable = shlex.join(command)
        for secret in secret_values:
            if secret:
                printable = printable.replace(secret, "<redacted>")
        printable = redact(printable)
        if self.logger:
            self.logger.debug("$ %s", printable)
        if self.dry_run:
            return CommandResult(command, 0, "", "", 0.0)

        command_env = self._environment(env, inherit_environment=inherit_environment)
        attempts = retries + 1
        started = time.monotonic()
        result: CommandResult | None = None

        for attempt in range(1, attempts + 1):
            process = subprocess.Popen(
                command,
                cwd=str(cwd) if cwd else None,
                env=command_env,
                stdin=subprocess.PIPE if input_text is not None else None,
                stdout=subprocess.PIPE if capture else None,
                stderr=subprocess.PIPE if capture else None,
                text=True,
                start_new_session=True,
            )
            try:
                stdout, stderr = process.communicate(input=input_text, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                self._terminate_group(process, terminate_grace)
                stdout, stderr = process.communicate()
                if attempt < attempts:
                    time.sleep(min(2**attempt, 10))
                    continue
                raise CommandError(f"Tiempo agotado ejecutando: {printable}", retryable=True) from exc
            except BaseException:
                self._terminate_group(process, terminate_grace)
                raise

            result = CommandResult(
                command,
                process.returncode,
                stdout or "",
                stderr or "",
                time.monotonic() - started,
            )
            if result.returncode == 0:
                break
            if attempt < attempts and (not retry_codes or result.returncode in retry_codes):
                time.sleep(min(2**attempt, 10))
                continue
            break

        assert result is not None
        if check and result.returncode != 0:
            detail = redact(result.stderr.strip() or result.stdout.strip())
            if len(detail) > 1000:
                detail = detail[-1000:]
            raise CommandError(f"Falló ({result.returncode}) {printable}{': ' + detail if detail else ''}")
        return result
