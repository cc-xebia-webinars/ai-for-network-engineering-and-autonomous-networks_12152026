"""Build the sample database: the fleet, 180 days of readings, and the failures that happened.

Run it with `uv run python -m optics.seed --reset` to throw the old database away and rebuild it.
"""

import argparse
import sqlite3
from datetime import timedelta
from pathlib import Path

from optics.common import DB_PATH, START
from optics.scenario import MODELS, build_fleet, simulate, site_ambient

SCHEMA = """
CREATE TABLE models (
    model TEXT PRIMARY KEY, speed_gbps INTEGER, rx_nominal_dbm REAL, rx_low_warn_dbm REAL,
    tx_bias_nominal_ma REAL, temperature_nominal_c REAL
);
CREATE TABLE optics (
    optic_id TEXT PRIMARY KEY, site TEXT, device TEXT, port TEXT, link_type TEXT, peer TEXT,
    speed_gbps INTEGER, model TEXT REFERENCES models(model), lot TEXT, install_date TEXT
);
CREATE TABLE readings (
    optic_id TEXT REFERENCES optics(optic_id), date TEXT, rx_power_dbm REAL, tx_power_dbm REAL,
    tx_bias_ma REAL, temperature_c REAL, fec_corrected INTEGER, fec_uncorrected INTEGER,
    PRIMARY KEY (optic_id, date)
);
CREATE TABLE failures (
    optic_id TEXT REFERENCES optics(optic_id), failure_date TEXT, signature TEXT
);
"""


def build(path: Path = DB_PATH) -> None:
    """Create the database at path, replacing any file already there. Prints nothing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    fleet, failures, bait = build_fleet()
    dates = [(START + timedelta(days=i)).isoformat() for i in range(180)]
    ambient = {}

    # Written to a temporary file first, so a server that starts while we build never sees half.
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT INTO models VALUES (?, ?, ?, ?, ?, ?)",
            [
                (s.name, s.speed_gbps, s.rx_dbm, s.rx_low_warn_dbm, s.bias_ma, s.temp_c)
                for s in MODELS.values()
            ],
        )
        conn.executemany(
            "INSERT INTO optics VALUES (:optic_id, :site, :device, :port, :link_type, :peer,"
            " :speed_gbps, :model, :lot, :install_date)",
            fleet,
        )
        for row in fleet:
            oid = row["optic_id"]
            ambient.setdefault(row["site"], site_ambient(row["site"]))
            data = simulate(
                row, MODELS[row["model"]], failures.get(oid), oid in bait, ambient[row["site"]]
            )
            n = len(data["rx_power_dbm"])
            conn.executemany(
                "INSERT INTO readings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        oid,
                        dates[i],
                        float(data["rx_power_dbm"][i]),
                        float(data["tx_power_dbm"][i]),
                        float(data["tx_bias_ma"][i]),
                        float(data["temperature_c"][i]),
                        int(data["fec_corrected"][i]),
                        int(data["fec_uncorrected"][i]),
                    )
                    for i in range(n)
                ),
            )
        conn.executemany(
            "INSERT INTO failures VALUES (?, ?, ?)",
            [
                (oid, (START + timedelta(days=f.day)).isoformat(), f.signature)
                for oid, f in sorted(failures.items(), key=lambda kv: (kv[1].day, kv[0]))
                if f.day < 180
            ],
        )
        conn.commit()
    finally:
        conn.close()
    tmp.replace(path)


def main() -> None:
    from rich.console import Console
    from rich.table import Table

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="rebuild even if the data exists")
    args = parser.parse_args()
    if args.reset or not DB_PATH.exists():
        build()
    conn = sqlite3.connect(DB_PATH)
    scalar = lambda sql: conn.execute(sql).fetchone()[0]
    console = Console()
    console.print(
        f"Optics: {scalar('SELECT COUNT(*) FROM optics')}   "
        f"Days: {scalar('SELECT COUNT(DISTINCT date) FROM readings')} "
        f"({scalar('SELECT MIN(date) FROM readings')} to {scalar('SELECT MAX(date) FROM readings')})   "
        f"Readings: {scalar('SELECT COUNT(*) FROM readings'):,}   "
        f"Failures: {scalar('SELECT COUNT(*) FROM failures')}"
    )
    table = Table(title="Fleet and failures by optic model")
    for col in ("Model", "Speed", "Optics", "Failures", "Failure rate"):
        table.add_column(col, justify="left" if col == "Model" else "right")
    rows = conn.execute(
        "SELECT o.model, o.speed_gbps, COUNT(*), COUNT(f.optic_id) FROM optics o"
        " LEFT JOIN failures f USING (optic_id) GROUP BY o.model ORDER BY o.model"
    ).fetchall()
    for model, speed, optics, failures in rows:
        table.add_row(model, f"{speed}G", str(optics), str(failures), f"{failures / optics:.1%}")
    console.print(table)
    console.print(f"Database: {DB_PATH.relative_to(DB_PATH.parent.parent)}")


if __name__ == "__main__":
    main()
