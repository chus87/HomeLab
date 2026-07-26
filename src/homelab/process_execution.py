from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from .logging import LoggerPort, redact

@dataclass(frozen=True, slots=True)
class ProcessRequest:
    command: tuple[str, ...]
    cwd: Path | None = None
    env: Mapping[str, str] | None = None
    inherit_environment: bool = True
    timeout: float | None = None
    capture: bool = True
    input_text: str | None = None
    terminate_grace: float = 5.0

    @classmethod
    def from_args(
        cls,
        args: Sequence[str | os.PathLike[str]],
        **kwargs: object,
    ) -> ProcessRequest:
        return cls(command=tuple(str(item) for item in args), **kwargs)  # type: ignore[arg-type]


class OutputSanitizer:
    def __init__(self, secrets: Sequence[str] = ()) -> None:
        self._secrets = tuple(secret for secret in secrets if secret)

    def sanitize(self, value: str) -> str:
        result = value
        for secret in self._secrets:
            result = result.replace(secret, "<redacted>")
        return redact(result)


class ProcessSpawner:
    @staticmethod
    def environment(
        env: Mapping[str, str] | None,
        *,
        inherit_environment: bool,
    ) -> dict[str, str]:
        merged = os.environ.copy() if inherit_environment else {}
        if env:
            merged.update({str(key): str(value) for key, value in env.items()})
        return merged

    def spawn(self, request: ProcessRequest) -> subprocess.Popen[str]:
        return subprocess.Popen(
            request.command,
            cwd=str(request.cwd) if request.cwd else None,
            env=self.environment(request.env, inherit_environment=request.inherit_environment),
            stdin=subprocess.PIPE if request.input_text is not None else None,
            stdout=subprocess.PIPE if request.capture else None,
            stderr=subprocess.PIPE if request.capture else None,
            text=True,
            start_new_session=True,
        )


class ProcessTerminator:
    @staticmethod
    def terminate(process: subprocess.Popen[str], grace_seconds: float = 5.0) -> None:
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
            except subprocess.TimeoutExpired:  # pragma: no cover
                pass


class ProcessMonitor:
    def __init__(self, terminator: ProcessTerminator | None = None) -> None:
        self.terminator = terminator or ProcessTerminator()

    def communicate(
        self,
        process: subprocess.Popen[str],
        request: ProcessRequest,
    ) -> tuple[str, str]:
        try:
            stdout, stderr = process.communicate(
                input=request.input_text,
                timeout=request.timeout,
            )
        except subprocess.TimeoutExpired:
            self.terminator.terminate(process, request.terminate_grace)
            process.communicate()
            raise
        except BaseException:
            self.terminator.terminate(process, request.terminate_grace)
            raise
        return stdout or "", stderr or ""
