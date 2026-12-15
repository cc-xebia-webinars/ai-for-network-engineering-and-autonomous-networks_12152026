"""Push the compiled configs to the network. Here that means writing the simulated running state."""

import sys

from rich.table import Table

from ibn import compile as compiler
from ibn import paths, store
from ibn.intent import IntentError, load_intent
from ibn.ui import console


def deploy() -> int:
    """Always a fresh deployment: whatever was running is replaced by the compiled configs."""
    intent = load_intent()
    configs = compiler.read_configs(paths.BUILD_DIR)
    store.create(configs, intent.site)
    return len(configs)


def main() -> int:
    try:
        count = deploy()
    except IntentError as exc:
        console.print("[red]Can't deploy.[/red] " + " ".join(exc.problems))
        return 1
    conn = store.connect()
    util = store.load_utilization(conn)
    table = Table(title="Running network", title_justify="left")
    table.add_column("Configs deployed", justify="right")
    table.add_column("Interfaces up", justify="right")
    table.add_column("Busiest uplink", justify="right")
    up = conn.execute("SELECT COUNT(*) FROM interface_state WHERE admin = 'up'").fetchone()[0]
    table.add_row(str(count), str(up), f"{max(util.values())}%")
    console.print(table)
    console.print(f"[green]Deployed {count} devices.[/green] State saved to data/network.db")
    return 0


if __name__ == "__main__":
    sys.exit(main())
