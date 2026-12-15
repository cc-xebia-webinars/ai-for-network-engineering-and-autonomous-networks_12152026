"""Learned baselines: what's normal for each interface at each hour of the week.

    uv run python -m netwatch.baseline

For every interface and every hour of the week (Monday 00:00 to 01:00 is hour 0), the baseline
is the median of the four history weeks and the median absolute deviation (MAD), which is a
spread measure that a few odd points can't distort. A new reading is unusual when it's more than
K robust deviations from the median for its hour.
"""

import numpy as np
import pandas as pd
from matplotlib import dates as mdates
from matplotlib import pyplot as plt
from rich.table import Table

from netwatch import data, scoring

K = 5.0
MIN_RUN = 3  # consecutive 5-minute samples before a reading counts as anomalous
KEYS = ["device", "interface", "how"]

# The smallest spread worth reacting to. Without a floor, a counter that's always zero would
# make a single error look infinitely unusual.
METRICS = {
    "util_pct": {"floor": 1.5, "side": "both"},
    "errors": {"floor": 2.0, "side": "up"},
    "discards": {"floor": 4.0, "side": "up"},
    "rx_power_dbm": {"floor": 0.4, "side": "down"},
}


def learn(samples: pd.DataFrame) -> pd.DataFrame:
    """Median and robust spread per interface and hour of week, from the history weeks."""
    history = samples[samples["ts"] < data.EVAL_START].copy()
    history["how"] = data.hour_of_week(history["ts"])
    groups = history.groupby(KEYS)
    learned = {}
    for metric, rule in METRICS.items():
        median = groups[metric].transform("median")
        mad = (
            (history[metric] - median).abs().groupby([history[k] for k in KEYS]).transform("median")
        )
        history[f"{metric}_med"] = median
        history[f"{metric}_scale"] = np.maximum(1.4826 * mad, rule["floor"])
        learned[f"{metric}_med"] = "first"
        learned[f"{metric}_scale"] = "first"
    return history.groupby(KEYS).agg(learned).reset_index()


def zscores(frame: pd.DataFrame, baseline: pd.DataFrame) -> pd.DataFrame:
    """Add each metric's robust z-score (deviations from the hour's median) to a frame."""
    frame = frame.copy()
    frame["how"] = data.hour_of_week(frame["ts"])
    frame = frame.merge(baseline, on=KEYS, how="left")
    for metric in METRICS:
        frame[f"{metric}_z"] = (frame[metric] - frame[f"{metric}_med"]) / frame[f"{metric}_scale"]
    return frame


def score(samples: pd.DataFrame, baseline: pd.DataFrame | None = None) -> pd.DataFrame:
    """Score the evaluation week and flag readings far from their baseline."""
    baseline = learn(samples) if baseline is None else baseline
    week = samples[samples["ts"] >= data.EVAL_START].reset_index(drop=True)
    week = zscores(week, baseline)
    flagged = pd.Series(False, index=week.index)
    for metric, rule in METRICS.items():
        z = week[f"{metric}_z"]
        hit = {"up": z > K, "down": z < -K, "both": z.abs() > K}[rule["side"]]
        week[f"{metric}_flag"] = hit
        flagged |= hit
    week["flag"] = data.sustained(week, flagged, MIN_RUN)
    return week


def plot_band(week: pd.DataFrame, interface: tuple[str, str]):
    """One uplink across the week, with the static line and the learned normal band."""
    rows = week[(week["device"] == interface[0]) & (week["interface"] == interface[1])]
    x = rows["ts"].dt.tz_localize(None)
    fig, ax = plt.subplots(figsize=(13, 6.5))
    low = (rows["util_pct_med"] - K * rows["util_pct_scale"]).clip(lower=0)
    high = (rows["util_pct_med"] + K * rows["util_pct_scale"]).clip(upper=100)
    ax.fill_between(x, low, high, color="#9ecae1", alpha=0.7, step="post", label="Learned normal")
    ax.plot(x, rows["util_pct"], color="#08519c", linewidth=1.3, label="Utilization")
    ax.axhline(80, color="#d62728", linestyle="--", linewidth=2, label="Static rule: 80%")
    ax.annotate(
        "Nightly backups:\ninside the normal band",
        xy=(pd.Timestamp("2026-11-04 01:50"), 86),
        xytext=(pd.Timestamp("2026-11-04 08:00"), 90),
        fontsize=14,
        arrowprops={"arrowstyle": "->", "linewidth": 1.5},
    )
    ax.annotate(
        "Unplanned Thursday backup:\noutside the band,\nunder the 80% rule",
        xy=(pd.Timestamp("2026-11-05 14:45"), 75),
        xytext=(pd.Timestamp("2026-11-05 19:00"), 55),
        fontsize=14,
        arrowprops={"arrowstyle": "->", "linewidth": 1.5},
    )
    ax.set_ylim(0, 100)
    ax.set_ylabel("Utilization (%)", fontsize=14)
    ax.set_title(
        f"{interface[0]} {interface[1]}: learned baseline vs static threshold", fontsize=17
    )
    ax.xaxis.set_major_locator(mdates.DayLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%a %d %b"))
    ax.tick_params(labelsize=13)
    ax.legend(loc="upper left", fontsize=13)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    data.OUTPUT_DIR.mkdir(exist_ok=True)
    path = data.OUTPUT_DIR / "baseline-vs-threshold.png"
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return path


def main() -> None:
    samples = data.load_samples()
    week = score(samples)
    out = data.console()
    events = scoring.load_events()

    table = Table(title="Baseline flags, evaluation week")
    table.add_column("Metric")
    table.add_column("Flagged samples", justify="right")
    table.add_column("Interfaces", justify="right")
    for metric in METRICS:
        hit = week[week[f"{metric}_flag"] & week["flag"]]
        table.add_row(metric, f"{len(hit):,}", str(hit.groupby(["device", "interface"]).ngroups))
    out.print(table)

    busy = week[week["util_pct_flag"] & week["flag"]]
    in_backup = scoring.in_events(busy, events[events["is_problem"] == 0])
    out.print(f"Utilization flags inside the nightly backup windows: {len(in_backup)}")
    surge = scoring.in_events(week[week["flag"]], events[events["event_id"] == "P3"])
    peak = week.loc[surge.index, "util_pct"].max() if len(surge) else float("nan")
    out.print(f"Unplanned-backup samples flagged: {len(surge)} (peak utilization {peak:.1f}%)")
    first = scoring.first_detection(events, week[week["flag"]])
    for event_id, when in first.items():
        label = events.loc[events["event_id"] == event_id, "label"].iloc[0]
        out.print(f"First flag for {label}: {data.fmt(when)}")
    path = plot_band(week, ("dc1-leaf3", "Ethernet1/49"))
    out.print(f"Chart: {path}")


if __name__ == "__main__":
    main()
