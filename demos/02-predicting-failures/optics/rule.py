"""The static alarm most monitoring systems already have, and how well it does.

The rule fires when received power drops below the optic model's low-warning threshold, or when
any uncorrected FEC error shows up. Run this module to score it over all 180 days.
"""

import numpy as np
from rich.console import Console
from rich.table import Table

from optics.common import HORIZON, day_date
from optics.data import Panel, load_panel, windows


def alarm_matrix(panel: Panel) -> np.ndarray:
    """True on every optic-day where the rule fires."""
    threshold = panel.optics["rx_low_warn_dbm"].to_numpy()[:, None]
    low_rx = panel.values["rx_power_dbm"] < threshold
    return low_rx | (panel.values["fec_uncorrected"] > 0)


def rule_severity(panel: Panel, lookback: int = 7) -> np.ndarray:
    """How hard the rule is firing for each optic-day, or -inf when it has no open alarm.

    An alarm stays open for `lookback` days. Severity is how far below the threshold received
    power got, so the optics furthest into trouble come first.
    """
    alarms = windows(alarm_matrix(panel).astype(float), lookback)
    open_alarm = np.fmax.reduce(alarms, axis=2) > 0
    threshold = panel.optics["rx_low_warn_dbm"].to_numpy()[:, None]
    worst_margin = np.fmin.reduce(
        windows(panel.values["rx_power_dbm"] - threshold, lookback), axis=2
    )
    return np.where(open_alarm, -worst_margin, -np.inf)


def score(panel: Panel) -> dict:
    """Score the rule against the failures: caught, warning time, and false alarms."""
    alarms = alarm_matrix(panel)
    warnings = []
    for i, fday in enumerate(panel.failure_day):
        if np.isnan(fday):
            continue
        fday = int(fday)
        window = alarms[i, max(0, fday - HORIZON) : fday]
        if window.any():
            first = max(0, fday - HORIZON) + int(np.argmax(window))
            warnings.append(fday - first)
    failed = ~np.isnan(panel.failure_day)
    alarmed = alarms.any(axis=1)
    alarm_days = alarms.sum(axis=1)
    # An alarm is false when the optic doesn't fail within 14 days of it. An optic that fails
    # can still raise false alarms earlier, but for a summary the optic is the useful unit.
    false_optics = alarmed & ~failed
    chronic = false_optics & (alarm_days >= 10)
    return {
        "failures": int(failed.sum()),
        "caught": len(warnings),
        "median_warning_days": float(np.median(warnings)) if warnings else 0.0,
        "caught_3plus": sum(w >= 3 for w in warnings),
        "alarmed_optics": int(alarmed.sum()),
        "false_alarm_optics": int(false_optics.sum()),
        "chronic_false_optics": int(chronic.sum()),
        "chronic_ids": panel.optics.loc[chronic, "optic_id"].tolist(),
        "alarm_days_on_chronic": int(alarm_days[chronic].sum()),
    }


def main() -> None:
    panel = load_panel()
    result = score(panel)
    console = Console()
    first, last = day_date(0), day_date(179)
    table = Table(title=f"Static alarm, {first:%d %b} to {last:%d %b %Y}")
    table.add_column("Measure")
    table.add_column("Result", justify="right")
    table.add_row("Failures in the period", str(result["failures"]))
    pct = result["caught"] / result["failures"]
    table.add_row("Caught before failure (14 days)", f"{result['caught']} ({pct:.0%})")
    table.add_row("Caught with 3 or more days' warning", str(result["caught_3plus"]))
    table.add_row("Median warning when it did fire", f"{result['median_warning_days']:g} day(s)")
    table.add_row("Optics that raised an alarm", str(result["alarmed_optics"]))
    table.add_row("Of those, never failed", str(result["false_alarm_optics"]))
    table.add_row("Healthy but alarming 10+ days", str(result["chronic_false_optics"]))
    console.print(table)
    console.print("Healthy optics that alarm most often (long fiber runs, low but steady power):")
    alarms = alarm_matrix(panel).sum(axis=1)
    ids = panel.ids
    worst = sorted(result["chronic_ids"], key=lambda o: -alarms[ids.index(o)])[:5]
    for oid in worst:
        console.print(f"  {oid}: alarming on {alarms[ids.index(oid)]} of 180 days, never failed")


if __name__ == "__main__":
    main()
