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
        """Terminate the complete command session, not only its leader.

        ``start_new_session=True`` makes the leader PID the process-group ID.  The
        leader can exit immediately after SIGTERM while one of its children remains
        alive, so waiting successfully for the leader is not enough.  Always probe
        the original group and escalate it to SIGKILL when it still exists.
        """

        if os.name != "posix":  # pragma: no cover - Linux is the supported platform.
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=grace_seconds)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=grace_seconds)
            return

        process_group = process.pid
        try:
            os.killpg(process_group, signal.SIGTERM)
        except ProcessLookupError:
            # The complete group has already disappeared.  Reap the leader when it
            # has exited but has not yet been collected by subprocess.
            if process.poll() is None:
                try:
                    process.wait(timeout=grace_seconds)
                except subprocess.TimeoutExpired:
                    pass
            return

        try:
            process.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            pass

        try:
            os.killpg(process_group, 0)
        except ProcessLookupError:
            group_exists = False
        else:
            group_exists = True

        if group_exists:
            try:
                os.killpg(process_group, signal.SIGKILL)
            except ProcessLookupError:
                pass

        if process.poll() is None:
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
        secrets = tuple(str(secret) for secret in secret_values if secret)

        def sanitize(value: str) -> str:
            result = value
            for secret in secrets:
                result = result.replace(secret, "<redacted>")
            return redact(result)

        printable = sanitize(shlex.join(command))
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
            detail = sanitize(result.stderr.strip() or result.stdout.strip())
            if len(detail) > 1000:
                detail = detail[-1000:]
            raise CommandError(f"Falló ({result.returncode}) {printable}{': ' + detail if detail else ''}")
        return result
