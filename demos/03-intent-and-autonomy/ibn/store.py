"""The simulated running network: config text, interface states, and uplink utilization.

A real controller would read these from devices. Here they live in a SQLite file so the demo
can change them out from under the controller and watch it notice.
"""

import sqlite3
import zlib

from ibn import fabric, paths
from ibn.inventory import inventory
from ibn.model import Network

SCHEMA = """
CREATE TABLE running_config (device TEXT PRIMARY KEY, vendor TEXT NOT NULL, config TEXT NOT NULL);
CREATE TABLE interface_state (
    device TEXT NOT NULL, interface TEXT NOT NULL, admin TEXT NOT NULL, peer TEXT NOT NULL,
    PRIMARY KEY (device, interface)
);
CREATE TABLE utilization (
    device TEXT NOT NULL, interface TEXT NOT NULL, pct INTEGER NOT NULL,
    PRIMARY KEY (device, interface)
);
"""


def baseline_pct(device: str, port: str) -> int:
    """A repeatable stand-in for measured load: always between 20 and 54 percent."""
    return 20 + zlib.crc32(f"{device}:{port}".encode()) % 35


def baseline_utilization(site: str) -> dict[tuple[str, str], int]:
    """Utilization of every leaf and border uplink, keyed by (device, interface)."""
    return {(link.a, link.a_port): baseline_pct(link.a, link.a_port) for link in fabric.links(site)}


def connect() -> sqlite3.Connection:
    if not paths.DB_PATH.exists():
        raise FileNotFoundError(
            "There's no running network yet. Run 'uv run python -m ibn.deploy' first."
        )
    return sqlite3.connect(paths.DB_PATH)


def create(configs: dict[str, str], site: str) -> None:
    """Replace the running network with these configs, as a fresh deployment would."""
    paths.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    paths.DB_PATH.unlink(missing_ok=True)
    conn = sqlite3.connect(paths.DB_PATH)
    try:
        conn.executescript(SCHEMA)
        for device, text in configs.items():
            save_config(conn, device, text, site)
        conn.commit()
    finally:
        conn.close()


def save_config(conn: sqlite3.Connection, device: str, text: str, site: str | None = None) -> None:
    """Write one device's running config and refresh what's derived from it."""
    site = site or device.split("-", 1)[0]
    facts = inventory(site)
    model = Network(site, {device: text}).devices[device]
    conn.execute(
        "INSERT OR REPLACE INTO running_config VALUES (?, ?, ?)",
        (device, facts[device].vendor, text),
    )
    conn.execute("DELETE FROM interface_state WHERE device = ?", (device,))
    peers = {p.name: p.peer for p in facts[device].ports}
    for port, up in model.interfaces.items():
        conn.execute(
            "INSERT INTO interface_state VALUES (?, ?, ?, ?)",
            (device, port, "up" if up else "down", peers.get(port, "")),
        )
    uplinks = {(link.a, link.a_port) for link in fabric.links(site)}
    for port, up in model.interfaces.items():
        if (device, port) in uplinks:
            pct = baseline_pct(device, port) if up else 0
            conn.execute("INSERT OR REPLACE INTO utilization VALUES (?, ?, ?)", (device, port, pct))
    conn.commit()


def load_configs(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT device, config FROM running_config ORDER BY device").fetchall()
    return dict(rows)


def load_utilization(conn: sqlite3.Connection) -> dict[tuple[str, str], int]:
    rows = conn.execute("SELECT device, interface, pct FROM utilization").fetchall()
    return {(d, i): pct for d, i, pct in rows}
