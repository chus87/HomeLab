from __future__ import annotations

from collections.abc import Callable, Sequence

from .context import ApplyTransaction

ApplyStep = Callable[[ApplyTransaction], None]


def run_apply_pipeline(transaction: ApplyTransaction, steps: Sequence[ApplyStep]) -> None:
    """Run explicit apply steps in order; rollback remains owned by the executor."""
    for step in steps:
        step(transaction)
