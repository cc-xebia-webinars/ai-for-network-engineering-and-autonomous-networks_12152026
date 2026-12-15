"""Data readiness: find what's wrong with the raw telemetry and fix it before any AI sees it.

    uv run python -m netwatch.readiness

Every later step reads the clean `samples` table this module writes. If the data isn't right
here, a baseline learns the wrong normal and a detector flags the wrong things, so it's the
step to get right first.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from rich.panel import Panel
from rich.table import Table

from netwatch import data

GRID_SECONDS = data.STEP_SECONDS
MAX_SKEW_MINUTES = 30
SKEW_SHARE = 0.5  # a device is skewed when most of its samples are off the 5-minute grid
LAG_WINDOW = 7 * 288  # one week is plenty to find a lag, and it predates the reboot


@dataclass
class Finding:
    problem: str
    devices: str
    rows: int
    fix: str


def _interval_rates(raw: pd.DataFrame, interface: tuple[str, str]) -> tuple[np.ndarray, np.ndarray]:
    """Seconds and byte counts per interval for one interface, with resets dropped."""
    rows = raw[(raw["device"] == interface[0]) & (raw["interface"] == interface[1])]
    rows = rows.sort_values("ts").head(LAG_WINDOW)
    seconds = (rows["ts"] - data.HISTORY_START).dt.total_seconds().to_numpy()
    delta = np.diff(rows["in_octets"].to_numpy().astype(float))
    return seconds[1:], np.where(delta >= 0, delta, np.nan)


def estimate_skew(raw: pd.DataFrame, device: str, inventory: pd.DataFrame) -> tuple[int, float]:
    """Find how many minutes a device's clock runs ahead, using what its neighbors saw.

    The spine's port on the same link measures the same traffic, so shifting the device's
    samples until they line up with the spine's is the evidence. Returns the lag in minutes and
    the correlation at that lag.
    """
    scores = np.zeros(2 * MAX_SKEW_MINUTES + 1)
    lags = np.arange(-MAX_SKEW_MINUTES, MAX_SKEW_MINUTES + 1)
    own_ports = inventory[inventory["device"] == device]
    for port in own_ports.itertuples():
        own_t, own_rate = _interval_rates(raw, (device, port.interface))
        peer_t, peer_rate = _interval_rates(raw, (port.peer_device, port.peer_interface))
        for i, lag in enumerate(lags):
            shifted = np.interp(peer_t, own_t - lag * 60, own_rate)
            ok = ~np.isnan(shifted) & ~np.isnan(peer_rate)
            ok[:10] = ok[-10:] = False
            scores[i] += np.corrcoef(shifted[ok], peer_rate[ok])[0, 1] / len(own_ports)
    best = int(scores.argmax())
    return int(lags[best]), float(scores[best])


def build_samples() -> tuple[pd.DataFrame, list[Finding], dict]:
    """Clean the raw table and save it as `samples`. Returns the samples, findings, and extras."""
    data.ensure_db()
    conn = data.connect()
    try:
        raw = pd.read_sql("SELECT * FROM raw_telemetry", conn)
    finally:
        conn.close()
    raw["ts"] = data.parse_ts(raw["ts"])
    inventory = data.inventory()
    findings: list[Finding] = []
    extras: dict = {"raw_rows": len(raw)}

    # 1. Names. A join to the inventory silently drops anything spelled differently.
    known = set(zip(inventory["device"], inventory["interface"], strict=True))
    pairs = list(zip(raw["device"], raw["interface"], strict=True))
    unmatched = pd.Series([pair not in known for pair in pairs], index=raw.index)
    raw["interface"] = raw["interface"].map(data.normalize_interface)
    still_wrong = set(zip(raw["device"], raw["interface"], strict=True)) - known
    assert not still_wrong, f"Names still don't match the inventory: {sorted(still_wrong)}"
    findings.append(
        Finding(
            "Interface names don't match the inventory",
            ", ".join(sorted(raw.loc[unmatched, "device"].str.removeprefix("dc1-").unique())),
            int(unmatched.sum()),
            "Strip the unit suffix, expand Eth to Ethernet",
        )
    )
    extras["join_loss_pct"] = 100 * unmatched.mean()

    # 2. Clocks. Off-grid timestamps show a clock is wrong, and a neighbor shows by how much.
    off_grid = (raw["ts"].dt.minute % 5) * 60 + raw["ts"].dt.second
    share = (off_grid > 0).groupby(raw["device"]).mean()
    skewed = share[share > SKEW_SHARE].index
    for device in skewed:
        minutes, correlation = estimate_skew(raw, device, inventory)
        raw.loc[raw["device"] == device, "ts"] -= pd.Timedelta(minutes=minutes)
        extras["skew"] = {"device": device, "minutes": minutes, "correlation": correlation}
        findings.append(
            Finding(
                "Clock skew",
                device.removeprefix("dc1-"),
                int((raw["device"] == device).sum()),
                f"Stamps {minutes} min late (r={correlation:.2f} vs peer); shifted back",
            )
        )
    raw["ts"] = raw["ts"].dt.round(f"{GRID_SECONDS}s")

    # 3. The grid. A complete grid makes gaps visible instead of letting them disappear.
    grid = pd.date_range(
        data.HISTORY_START, data.END, freq=f"{GRID_SECONDS}s", inclusive="left", tz="UTC"
    )
    present = raw.groupby("ts").size().reindex(grid, fill_value=0)
    missing = present[present == 0].index
    ports = inventory.sort_values(["device", "interface"], ignore_index=True)
    n_interfaces = len(ports)
    index = pd.MultiIndex.from_arrays(
        [
            np.repeat(ports["device"].to_numpy(), len(grid)),
            np.repeat(ports["interface"].to_numpy(), len(grid)),
            np.tile(grid, n_interfaces),
        ],
        names=["device", "interface", "ts"],
    )
    wide = raw.set_index(["device", "interface", "ts"]).reindex(index)
    if len(missing):
        findings.append(
            Finding(
                "Collection gap",
                "all devices",
                len(missing) * n_interfaces,
                f"{len(missing) * GRID_SECONDS // 60} min left empty, not interpolated",
            )
        )
        extras["gap"] = (missing.min(), missing.max() + pd.Timedelta(seconds=GRID_SECONDS))

    # 4. Counters. They only go up, so a drop means the device restarted.
    def deltas(column: str) -> tuple[np.ndarray, np.ndarray]:
        values = wide[column].to_numpy(dtype=float).reshape(n_interfaces, len(grid))
        step = np.full_like(values, np.nan)
        step[:, 1:] = np.diff(values, axis=1)
        return values, step

    octets, octet_step = deltas("in_octets")
    errors, error_step = deltas("in_errors")
    discards, discard_step = deltas("out_discards")
    resets = octet_step < 0
    speed = ports["speed_gbps"].to_numpy()[:, None]
    naive = octet_step * 8 / (speed * 1e9 * GRID_SECONDS) * 100
    extras["naive_min_util"] = float(np.nanmin(naive))
    for step, counter in ((octet_step, octets), (error_step, errors), (discard_step, discards)):
        negative = step < 0
        # The counter restarted inside the interval, so the new reading is what accumulated
        # since the restart.
        step[negative] = counter[negative]
    if resets.any():
        devices = sorted(set(ports["device"].to_numpy()[np.nonzero(resets)[0]]))
        findings.append(
            Finding(
                "Counter reset",
                ", ".join(d.removeprefix("dc1-") for d in devices),
                int(resets.sum()),
                "Counted the reading after the restart as the traffic since",
            )
        )

    samples = pd.DataFrame(
        {
            "ts": np.tile(grid.strftime("%Y-%m-%dT%H:%M:%SZ"), n_interfaces),
            "device": index.get_level_values("device"),
            "interface": index.get_level_values("interface"),
            "util_pct": (octet_step * 8 / (speed * 1e9 * GRID_SECONDS) * 100).ravel().round(3),
            "errors": error_step.ravel(),
            "discards": discard_step.ravel(),
            "rx_power_dbm": wide["rx_power_dbm"].to_numpy(),
        }
    )
    conn = data.connect()
    try:
        samples.to_sql("samples", conn, if_exists="replace", index=False, chunksize=50_000)
        conn.commit()
    finally:
        conn.close()
    order = {
        "Interface names don't match the inventory": 0,
        "Clock skew": 1,
        "Collection gap": 2,
        "Counter reset": 3,
    }
    findings.sort(key=lambda f: order[f.problem])
    extras["samples"] = len(samples)
    return samples, findings, extras


def main() -> None:
    _, findings, extras = build_samples()
    out = data.console()
    table = Table(title="Readiness report", show_lines=True)
    table.add_column("Problem", width=24)
    table.add_column("Devices", width=14)
    table.add_column("Rows", justify="right", width=7)
    table.add_column("Fix applied", width=40)
    for f in findings:
        table.add_row(f.problem, f.devices, f"{f.rows:,}", f.fix)
    out.print(table)
    out.print(
        Panel(
            f"A plain join to the inventory would drop {extras['join_loss_pct']:.0f}% of the rows.\n"
            f"A naive delta on the restarted counters reads {extras['naive_min_util']:,.0f}% "
            "utilization.\n"
            f"Clean `samples` table: {extras['samples']:,} rows on a complete 5-minute grid. "
            "Gaps are NULL.",
            title="What the problems would have cost",
        )
    )


if __name__ == "__main__":
    main()
