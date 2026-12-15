"""Shared console helpers so every command prints the same way and stays under 100 columns."""

import shutil

from rich.console import Console
from rich.table import Table
from rich.text import Text

console = Console(width=min(100, shutil.get_terminal_size((100, 24)).columns), highlight=False)


def short(name: str) -> str:
    """Drop the site prefix so paths and evidence fit on one line."""
    return name.split("-", 1)[1] if "-" in name and name.startswith("dc") else name


def results_table(results, title: str) -> Table:
    table = Table(title=title, title_justify="left", show_lines=False, expand=True)
    table.add_column("", no_wrap=True)
    table.add_column("Intent", no_wrap=True)
    table.add_column("Evidence", ratio=1)
    for r in results:
        status = Text("PASS", style="bold green") if r.passed else Text("FAIL", style="bold red")
        table.add_row(status, r.intent, r.evidence)
    return table


def diff_text(diff: str) -> Text:
    out = Text()
    for line in diff.splitlines():
        style = "green" if line.startswith("+") else "red" if line.startswith("-") else "dim"
        out.append(line + "\n", style=style if not line.startswith(("---", "+++")) else "bold")
    return out
