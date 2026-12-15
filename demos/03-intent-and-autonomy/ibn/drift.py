"""Simulate two changes made by hand on devices, outside the controller."""

import sys

from ibn import store
from ibn.ui import console


def apply_drift() -> int:
    conn = store.connect()
    try:
        configs = store.load_configs(conn)

        # A troubleshooting ticket: someone opens the dev filter wide, and forgets to close it.
        leaf5 = configs["dc1-leaf5"].splitlines(keepends=True)
        first = next(i for i, line in enumerate(leaf5) if "filter SEG-DEV term" in line)
        leaf5.insert(first, "set firewall family inet filter SEG-DEV term 5 then accept\n")
        store.save_config(conn, "dc1-leaf5", "".join(leaf5))

        # Someone shuts an uplink from the console and never mentions it.
        leaf2 = configs["dc1-leaf2"].splitlines(keepends=True)
        start = next(i for i, line in enumerate(leaf2) if line.startswith("interface Ethernet1/50"))
        end = next(i for i in range(start, len(leaf2)) if leaf2[i].strip() == "no shutdown")
        leaf2[end] = " shutdown\n"
        store.save_config(conn, "dc1-leaf2", "".join(leaf2))
    finally:
        conn.close()
    return 2


def main() -> int:
    changes = apply_drift()
    console.print(f"[bold yellow]{changes} changes made outside the controller.[/bold yellow]")
    console.print("Nothing in the intent file knows about them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
