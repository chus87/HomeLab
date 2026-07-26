from __future__ import annotations

import sys
import json
from collections.abc import Iterable

from rich.console import Console
from rich.table import Table

from ..errors import HomelabError
from ..presentation import JsonLinesPresenter, JsonPresenter


class Ui:
    def __init__(self, *, json_output: bool = False, json_lines: bool = False, defer_structured: bool = False) -> None:
        self.json_output = json_output
        self.json_lines = json_lines
        self._defer_structured = defer_structured
        self.console = Console() if not (json_output or json_lines) else None
        self._data: object = None
        self._warnings: list[str] = []
        self._messages: list[str] = []
        self._meta: dict[str, object] = {}
        self._finished = False

    @property
    def structured(self) -> bool:
        return self._defer_structured and (self.json_output or self.json_lines)

    def print(self, message: str = "") -> None:
        if self.structured:
            if message:
                self._messages.append(str(message))
        elif self.console:
            self.console.print(message)
        else:
            print(message)

    def info(self, message: str) -> None:
        if self.structured:
            self._messages.append(message)
        elif self.console:
            self.console.print(f"[blue][INFO][/blue] {message}")
        else:
            print(f"[INFO] {message}")

    def ok(self, message: str) -> None:
        if self.structured:
            self._messages.append(message)
        elif self.console:
            self.console.print(f"[green][ OK ][/green] {message}")
        else:
            print(f"[ OK ] {message}")

    def warning(self, message: str) -> None:
        if self.structured:
            self._warnings.append(message)
        elif self.console:
            self.console.print(f"[yellow][AVISO][/yellow] {message}")
        else:
            print(f"[AVISO] {message}", file=sys.stderr)

    def error(self, message: str) -> None:
        if self.structured:
            self._messages.append(message)
        elif self.console:
            self.console.print(f"[red][ERROR][/red] {message}")
        else:
            print(f"[ERROR] {message}", file=sys.stderr)

    def header(self, title: str) -> None:
        if self.structured:
            self._meta["title"] = title
        elif self.console:
            self.console.print(f"\n[bold]{title}[/bold]")
        else:
            print(f"\n{title}\n{'=' * len(title)}")

    def table(self, columns: list[str], rows: Iterable[Iterable[object]]) -> None:
        rows_list = [[str(value) for value in row] for row in rows]
        if self.structured:
            self._data = {"columns": columns, "rows": rows_list}
            return
        if self.console:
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

    def json(self, data: object) -> None:
        self._data = data
        if not self.structured:
            print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))

    def event(self, event: str, data: object) -> None:
        if self.json_lines:
            print(JsonLinesPresenter().event(event, data), flush=True)
        elif self.structured:
            events = self._meta.setdefault("events", [])
            assert isinstance(events, list)
            events.append({"event": event, "data": data})

    def finalize_success(self, *, command: str, exit_code: int = 0) -> None:
        if not self.structured or self._finished:
            return
        self._finished = True
        if self._messages:
            self._meta["messages"] = list(self._messages)
        self._meta.update({"command": command, "exit_code": exit_code})
        presenter = JsonLinesPresenter() if self.json_lines else JsonPresenter()
        print(presenter.success(self._data, warnings=self._warnings, meta=self._meta))

    def finalize_error(self, error: HomelabError, *, command: str) -> None:
        if not self.structured or self._finished:
            return
        self._finished = True
        self._meta.update({"command": command, "exit_code": error.exit_code})
        presenter = JsonLinesPresenter() if self.json_lines else JsonPresenter()
        print(presenter.failure(error, meta=self._meta))
