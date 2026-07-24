from __future__ import annotations

from pathlib import Path

from homelab.dotenv import parse_dotenv
from homelab.locks import file_lock


def test_dotenv_never_executes_shell(tmp_path: Path) -> None:
    marker = tmp_path / "executed"
    env = tmp_path / ".env"
    env.write_text(f'PAYLOAD="$(touch {marker})"\n', encoding="utf-8")
    values = parse_dotenv(env)
    assert values["PAYLOAD"].startswith("$(touch")
    assert not marker.exists()


def test_lock_is_released(tmp_path: Path) -> None:
    lock = tmp_path / "test.lock"
    with file_lock(lock, timeout=0):
        pass
    with file_lock(lock, timeout=0):
        pass
