"""Build the sample telemetry database: five weeks of raw collector data for the dc1 fabric.

    uv run python -m netwatch.seed           # build it if it's missing
    uv run python -m netwatch.seed --reset   # throw it away and rebuild

The raw table looks the way a collector really stores it: cumulative counters, a gauge, the
port names each device reports, and the timestamps each device stamps. It's deliberately messy.
"""

import argparse
import math
import sqlite3

import numpy as np
import pandas as pd
from rich.table import Table

from netwatch import data, fabric, scenario

LEVEL_RANGE = (0.85, 1.15)
REVERSE_SHARE = 0.8  # the return direction of a link carries less than the forward one
COMMON_NOISE = 0.05  # request and response traffic rise and fall together
OWN_NOISE = 0.015


def _index(moment) -> int:
    return round((moment - data.HISTORY_START).total_seconds() / data.STEP_SECONDS)


def _raw_name(device: str, port: str) -> str:
    leaf = int(device.rsplit("leaf", 1)[1]) if "leaf" in device else 0
    if leaf in scenario.UNIT_SUFFIX_LEAVES:
        return f"{port}.0"
    if leaf in scenario.SHORT_NAME_LEAVES:
        return port.replace("Ethernet", "Eth", 1)
    return port


def _traffic(rng, links, steps) -> dict[tuple[str, str], np.ndarray]:
    """In-direction utilization (percent) for both ends of every link."""
    hours = (np.arange(steps) * data.STEP_SECONDS / 3600) % 24
    day = np.arange(steps) // 288
    weekend = np.where(day % 7 >= 5, 0.55, 1.0)
    profile = (0.07 + 0.20 * np.exp(-0.5 * ((hours - 13) / 4.5) ** 2)) * weekend
    util = {}
    for link in links:
        level = rng.uniform(*LEVEL_RANGE)
        day_factor = rng.normal(1.0, 0.04, day.max() + 1)[day]
        common = rng.normal(0, COMMON_NOISE, steps)
        for end, share in (((link.b, link.b_port), 1.0), ((link.a, link.a_port), REVERSE_SHARE)):
            own = rng.normal(0, OWN_NOISE, steps)
            util[end] = 100 * level * share * profile * day_factor * (1 + common + own)
    return util


def build() -> None:
    """Create data/telemetry.db with the raw telemetry and the answer key used for scoring."""
    rng = np.random.default_rng(scenario.SEED)
    inventory = data.inventory()
    links = fabric.links(data.SITE)
    steps = data.STEPS
    keys = list(zip(inventory["device"], inventory["interface"], strict=True))
    row = {key: i for i, key in enumerate(keys)}
    speed = inventory["speed_gbps"].to_numpy()

    traffic = _traffic(rng, links, steps)
    util = np.vstack([traffic[key] for key in keys])
    errors = rng.poisson(0.3, (len(keys), steps)).astype(np.int64)
    discards = rng.poisson(0.6, (len(keys), steps)).astype(np.int64)
    rx = rng.normal(-2.5, 0.35, (len(keys), 1)) + rng.normal(0, 0.15, (len(keys), steps))
    events = []

    def add_event(event_id, label, kind, problem, onset, key, start, end):
        events.append((event_id, label, kind, problem, onset, *key, start, end))

    # Nightly backups, in history and in the evaluation week.
    backup = scenario.NIGHTLY_BACKUP
    backup_leaves = {f"{data.SITE}-leaf{n}" for n in backup["leaves"]}
    backup_rows = [
        row[end]
        for link in links
        if link.a in backup_leaves
        for end in ((link.a, link.a_port), (link.b, link.b_port))
    ]
    first = int(backup["start_hour"] * 12)
    last = int(backup["end_hour"] * 12)
    for night in range(steps // 288):
        window = slice(night * 288 + first, night * 288 + last)
        util[backup_rows, window] = backup["util_pct"] + rng.normal(
            0, backup["util_sd"], (len(backup_rows), last - first)
        )
        start = data.HISTORY_START + pd.Timedelta(days=night, hours=backup["start_hour"])
        end = data.HISTORY_START + pd.Timedelta(days=night, hours=backup["end_hour"])
        for r in backup_rows:
            add_event(
                f"B{night:02d}",
                "Scheduled nightly backup",
                "scheduled_backup",
                0,
                "sudden",
                keys[r],
                start,
                end,
            )

    # A line card failing on one spine.
    fault = scenario.LINE_CARD_FAULT
    fault_rows = [
        i
        for i, k in enumerate(keys)
        if k[0] == fault["device"] or inventory["peer_device"][i] == fault["device"]
    ]
    window = slice(_index(fault["start"]), _index(fault["end"]))
    width = window.stop - window.start
    errors[fault_rows, window] += rng.poisson(
        rng.uniform(*fault["errors"], (len(fault_rows), width))
    )
    discards[fault_rows, window] += rng.poisson(
        rng.uniform(*fault["discards"], (len(fault_rows), width))
    )
    for r in fault_rows:
        add_event("P1", "Line-card fault", "line_card_fault", 1, "sudden", keys[r], *_span(fault))

    # An optic that slowly fades.
    optic = scenario.SLOW_OPTIC
    k = row[(optic["device"], optic["interface"])]
    rx[k] += optic["rx_start_dbm"] - rx[k, : _index(optic["start"])].mean()
    since = np.maximum(np.arange(steps) - _index(optic["start"]), 0) * data.STEP_SECONDS / 3600
    rx[k] -= np.minimum(optic["rx_loss_db"] * (since / optic["rx_loss_hours"]) ** 2, 14.5)
    since = np.maximum(np.arange(steps) - _index(optic["errors_start"]), 0)
    since = since * data.STEP_SECONDS / 3600
    errors[k] += rng.poisson(optic["errors_peak"] * (since / optic["errors_peak_hours"]) ** 3)
    add_event(
        "P2",
        "Slow-burn optic",
        "optic_degradation",
        1,
        "gradual",
        keys[k],
        optic["start"],
        data.END,
    )

    # A backup nobody scheduled, below the static threshold.
    surge = scenario.UNUSUAL_BACKUP
    surge_rows = [
        row[end]
        for link in links
        if link.a == f"{data.SITE}-leaf{surge['leaf']}"
        for end in ((link.a, link.a_port), (link.b, link.b_port))
    ]
    window = slice(_index(surge["start"]), _index(surge["end"]))
    values = surge["util_pct"] + rng.normal(
        0, surge["util_sd"], (len(surge_rows), window.stop - window.start)
    )
    # The point of this event is that it stays under the 80% rule, so keep it there.
    util[surge_rows, window] = np.minimum(values, 79.0)
    for r in surge_rows:
        add_event("P3", "Unplanned backup", "unplanned_backup", 1, "sudden", keys[r], *_span(surge))

    # Counters: what the collector reads is the running total, not the rate.
    util = np.clip(util, 0.2, 99.5)
    octets = np.rint(util / 100 * speed[:, None] * 1e9 / 8 * data.STEP_SECONDS).astype(np.int64)
    counters = []
    for rate, low, high in (
        (octets, 10**12, 10**13),
        (errors, 10**3, 10**5),
        (discards, 10**4, 10**6),
    ):
        counter = rng.integers(low, high, (len(keys), 1)) + np.cumsum(rate, axis=1)
        counters.append(counter)
    # A reboot restarts the counters from zero part-way through an interval.
    reset_at = math.ceil(
        (scenario.COUNTER_RESET["at"] - data.HISTORY_START).total_seconds() / data.STEP_SECONDS
    )
    for r, key in enumerate(keys):
        if key[0] == scenario.COUNTER_RESET["device"]:
            for counter, rate in zip(counters, (octets, errors, discards), strict=True):
                after = np.cumsum(rate[r, reset_at:])
                counter[r, reset_at:] = after - rate[r, reset_at] + int(0.6 * rate[r, reset_at])

    # The raw table.
    grid = data.HISTORY_START.timestamp() + np.arange(steps) * data.STEP_SECONDS
    gap = scenario.COLLECTION_GAP
    keep = ~((grid >= gap["start"].timestamp()) & (grid < gap["end"].timestamp()))
    frames = []
    for r, (device, port) in enumerate(keys):
        stamps = grid[keep]
        if device == scenario.CLOCK_SKEW["device"]:
            stamps = stamps + scenario.CLOCK_SKEW["minutes"] * 60
        frames.append(
            pd.DataFrame(
                {
                    "ts": np.datetime_as_string(
                        stamps.astype("int64").astype("datetime64[s]"), timezone="UTC"
                    ),
                    "device": device,
                    "interface": _raw_name(device, port),
                    "in_octets": counters[0][r, keep],
                    "in_errors": counters[1][r, keep],
                    "out_discards": counters[2][r, keep],
                    "rx_power_dbm": rx[r, keep].round(2),
                }
            )
        )
    raw = pd.concat(frames, ignore_index=True)
    event_table = pd.DataFrame(
        events,
        columns=[
            "event_id",
            "label",
            "kind",
            "is_problem",
            "onset",
            "device",
            "interface",
            "start_ts",
            "end_ts",
        ],
    )
    for column in ("start_ts", "end_ts"):
        event_table[column] = pd.to_datetime(event_table[column], utc=True).dt.strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    data.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = data.DB_PATH.with_suffix(".building")
    temporary.unlink(missing_ok=True)
    conn = sqlite3.connect(temporary)
    try:
        raw.to_sql("raw_telemetry", conn, index=False, chunksize=50_000)
        event_table.to_sql("events", conn, index=False)
        conn.commit()
    finally:
        conn.close()
    temporary.replace(data.DB_PATH)


def _span(spec: dict) -> tuple:
    return spec["start"], spec["end"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the sample telemetry database.")
    parser.add_argument("--reset", action="store_true", help="delete and rebuild the database")
    args = parser.parse_args()
    if args.reset:
        data.DB_PATH.unlink(missing_ok=True)
    existed = data.DB_PATH.exists()
    data.ensure_db()

    conn = data.connect()
    try:
        raw = pd.read_sql("SELECT device, interface, ts FROM raw_telemetry", conn)
    finally:
        conn.close()
    out = data.console()
    table = Table(title="Raw telemetry in data/telemetry.db", show_header=False)
    table.add_column(style="bold")
    table.add_column()
    table.add_row("Devices", str(raw["device"].nunique()))
    table.add_row("Interfaces", str(len(raw.groupby(["device", "interface"]))))
    table.add_row("Rows", f"{len(raw):,}")
    table.add_row("First sample", raw["ts"].min())
    table.add_row("Last sample", raw["ts"].max())
    table.add_row("Status", "already existed" if existed else "built just now")
    out.print(table)


if __name__ == "__main__":
    main()
