from __future__ import annotations

import json

from homelab.ui.console import Ui


def test_plain_ui_writes_messages_tables_and_json_to_expected_streams(capsys) -> None:
    ui = Ui(json_output=True)

    ui.print("texto")
    ui.info("información")
    ui.ok("correcto")
    ui.warning("aviso")
    ui.error("error")
    ui.header("Título")
    ui.table(["A", "Columna"], [[1, "x"], [20, "largo"]])
    ui.json({"z": 1, "á": "sí"})

    captured = capsys.readouterr()
    assert "texto" in captured.out
    assert "[INFO] información" in captured.out
    assert "[ OK ] correcto" in captured.out
    assert "Título\n======" in captured.out
    assert "A   Columna" in captured.out
    assert "20  largo" in captured.out
    assert json.loads(captured.out[captured.out.index("{"):]) == {"z": 1, "á": "sí"}
    assert "[AVISO] aviso" in captured.err
    assert "[ERROR] error" in captured.err


class RecordingConsole:
    def __init__(self) -> None:
        self.values: list[object] = []

    def print(self, value: object = "") -> None:
        self.values.append(value)


def test_rich_ui_formats_messages_and_builds_table() -> None:
    ui = Ui(json_output=True)
    console = RecordingConsole()
    ui.console = console  # type: ignore[assignment]

    ui.info("info")
    ui.ok("ok")
    ui.warning("warning")
    ui.error("error")
    ui.header("Cabecera")
    ui.table(["Uno", "Dos"], [[1, 2]])

    assert console.values[:5] == [
        "[blue][INFO][/blue] info",
        "[green][ OK ][/green] ok",
        "[yellow][AVISO][/yellow] warning",
        "[red][ERROR][/red] error",
        "\n[bold]Cabecera[/bold]",
    ]
    table = console.values[-1]
    assert getattr(table, "columns")[0].header == "Uno"
    assert getattr(table, "row_count") == 1
