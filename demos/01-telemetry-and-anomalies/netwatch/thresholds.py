"""Static threshold rules on the evaluation week, scored against the answer key.

    uv run python -m netwatch.thresholds

An alert is one interface breaching one rule, from the first breaching sample until the rule has
been quiet for CLEAR_AFTER samples. That's how a monitoring system opens and closes alerts, so
it's the fairest count of what an on-call engineer would actually receive.
"""

import numpy as np
import pandas as pd
from rich.table import Table

from netwatch import data, scoring

CLEAR_AFTER = 12

RULES = {
    "High utilization (> 80%)": ("util_pct", ">", 80.0),
    "Errors (> 50 per 5 min)": ("errors", ">", 50.0),
    "Discards (> 100 per 5 min)": ("discards", ">", 100.0),
    "Low rx power (< -10 dBm)": ("rx_power_dbm", "<", -10.0),
}


def build_alerts(samples: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Return the alerts, and how many raw breaching samples each rule saw."""
    week = samples[samples["ts"] >= data.EVAL_START]
    alerts, raw_counts = [], {}
    for rule, (metric, op, limit) in RULES.items():
        raw_counts[rule] = 0
        for (device, interface), rows in week.groupby(["device", "interface"]):
            values = rows[metric]
            breach = (values > limit) if op == ">" else (values < limit)
            positions = np.flatnonzero(breach.to_numpy())
            raw_counts[rule] += len(positions)
            if not len(positions):
                continue
            starts = np.r_[0, np.flatnonzero(np.diff(positions) > CLEAR_AFTER) + 1]
            ends = np.r_[starts[1:] - 1, len(positions) - 1]
            for first, last in zip(starts, ends, strict=True):
                alerts.append(
                    {
                        "rule": rule,
                        "device": device,
                        "interface": interface,
                        "start": rows["ts"].iloc[positions[first]],
                        "end": rows["ts"].iloc[positions[last]],
                        "samples": int(last - first + 1),
                    }
                )
    columns = ["rule", "device", "interface", "start", "end", "samples"]
    return pd.DataFrame(alerts, columns=columns), raw_counts


def score(alerts: pd.DataFrame, events: pd.DataFrame) -> dict:
    """Which alerts matched a real problem, which didn't, and which problems were missed."""
    problems = events[events["is_problem"] == 1]
    alerts = alerts.assign(event=scoring.event_ids(alerts, problems))
    # A utilization alert during a scheduled backup is the backup talking, even when the same
    # interface has a real problem going on at the same time.
    busy = alerts["rule"].str.startswith("High utilization")
    backups = scoring.in_events(alerts[busy], events[events["is_problem"] == 0])
    alerts.loc[backups.index, "event"] = ""
    real = alerts[alerts["event"] != ""]
    false = alerts[alerts["event"] == ""]
    found = set(real["event"])
    labels = problems.drop_duplicates("event_id").set_index("event_id")["label"]
    return {
        "alerts": len(alerts),
        "real": len(real),
        "false": len(false),
        "false_in_backups": len(backups),
        "found": sorted(found),
        "missed": [labels[e] for e in labels.index if e not in found],
        "problems": len(labels),
        "first": scoring.first_detection(events, real),
        "by_event": real.groupby("event").size().to_dict(),
    }


def main() -> None:
    samples = data.load_samples()
    events = scoring.load_events()
    alerts, raw_counts = build_alerts(samples)
    result = score(alerts, events)
    out = data.console()

    table = Table(title="Static rules on the evaluation week")
    table.add_column("Rule")
    table.add_column("Alerts", justify="right")
    table.add_column("Breaching samples", justify="right")
    for rule in RULES:
        table.add_row(rule, str(int((alerts["rule"] == rule).sum())), f"{raw_counts[rule]:,}")
    table.add_row("Total", str(result["alerts"]), f"{sum(raw_counts.values()):,}", style="bold")
    out.print(table)

    score_table = Table(title="Scored against the answer key")
    score_table.add_column("Question")
    score_table.add_column("Answer", justify="right")
    score_table.add_row("Alerts that belong to a real problem", str(result["real"]))
    score_table.add_row("False positives", str(result["false"]))
    score_table.add_row("  of which nightly backups", str(result["false_in_backups"]))
    score_table.add_row("Real problems detected", f"{len(result['found'])} of {result['problems']}")
    score_table.add_row("Real problems missed", ", ".join(result["missed"]) or "none")
    out.print(score_table)
    gradual = events[(events["onset"] == "gradual")].iloc[0]
    when = result["first"].get(gradual["event_id"])
    started = gradual["start_ts"]
    if when is not None:
        out.print(
            f"{gradual['label']}: the drift began {data.fmt(started)}, "
            f"the first static alert came {data.fmt(when)}."
        )


if __name__ == "__main__":
    main()
