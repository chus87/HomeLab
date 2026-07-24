from __future__ import annotations

import json
import sys
from typing import Any, Iterable

try:
    from rich.console import Console
    from rich.table import Table
except ImportError:  # pragma: no cover
    Console = None
    Table = None


class Ui:
    def __init__(self, *, json_output: bool = False) -> None:
        self.json_output = json_output
        self.console = Console() if Console is not None and not json_output else None

    def print(self, message: str = "") -> None:
        if self.console:
            self.console.print(message)
        else:
            print(message)

    def info(self, message: str) -> None:
        self.print(f"[blue][INFO][/blue] {message}" if self.console else f"[INFO] {message}")

    def ok(self, message: str) -> None:
        self.print(f"[green][ OK ][/green] {message}" if self.console else f"[ OK ] {message}")

    def warning(self, message: str) -> None:
        if self.console:
            self.console.print(f"[yellow][AVISO][/yellow] {message}")
        else:
            print(f"[AVISO] {message}", file=sys.stderr)

    def error(self, message: str) -> None:
        if self.console:
            self.console.print(f"[red][ERROR][/red] {message}")
        else:
            print(f"[ERROR] {message}", file=sys.stderr)

    def header(self, title: str) -> None:
        self.print(f"\n[bold]{title}[/bold]" if self.console else f"\n{title}\n{'=' * len(title)}")

    def table(self, columns: list[str], rows: Iterable[Iterable[Any]]) -> None:
        rows_list = [[str(value) for value in row] for row in rows]
        if self.console and Table is not None:
            table = Table(show_header=True, header_style="bold")
            for column in columns:
                table.add_column(column)
            for row in rows_list:
                table.add_row(*row)
            self.console.print(table)
            return
        widths = [len(column) for column in columns]
        for row in rows_list:
            for index, value in enumerate(row):
                widths[index] = max(widths[index], len(value))
        print("  ".join(column.ljust(widths[index]) for index, column in enumerate(columns)))
        print("  ".join("-" * width for width in widths))
        for row in rows_list:
            print("  ".join(value.ljust(widths[index]) for index, value in enumerate(row)))

    def json(self, data: Any) -> None:
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
