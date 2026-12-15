"""Assurance: read the running network, verify every intent, and show what drifted."""

import difflib
import sys

from rich.panel import Panel

from ibn import compile as compiler
from ibn import store
from ibn.intent import IntentError, load_intent
from ibn.model import Network
from ibn.ui import console, diff_text, results_table
from ibn.verify import verify_all


def unified(device: str, running: str, intended: str, context: int = 1) -> str:
    return "".join(
        difflib.unified_diff(
            running.splitlines(keepends=True),
            intended.splitlines(keepends=True),
            fromfile=f"{device} running",
            tofile=f"{device} intended",
            n=context,
        )
    )


def assess(intent, conn):
    """Return (results, running configs, intended configs) for the network as it is now."""
    running = store.load_configs(conn)
    intended = compiler.render_all(intent)
    results = verify_all(intent, Network(intent.site, running), store.load_utilization(conn))
    return results, running, intended


def main() -> int:
    try:
        intent = load_intent()
        conn = store.connect()
    except (IntentError, FileNotFoundError) as exc:
        console.print(f"[red]{exc}[/red]")
        return 1
    results, running, intended = assess(intent, conn)
    conn.close()
    console.print(results_table(results, "Assurance: the running network against the intent"))
    failed = [r for r in results if not r.passed]
    drifted = [d for d in intended if running.get(d) != intended[d]]
    if failed:
        console.print(f"[bold red]{len(failed)} intent violations[/bold red]")
    else:
        console.print("[bold green]Every intent holds.[/bold green]")
    for device in drifted:
        diff = unified(device, running[device], intended[device])
        console.print(Panel(diff_text(diff), title=f"{device} drifted", title_align="left"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
