"""Multivariate anomaly detection with an Isolation Forest.

    uv run python -m netwatch.detect

A per-metric baseline asks "is this one number unusual?". An Isolation Forest looks at all of
an interface's numbers together and asks "is this combination unusual?". It's trained only on
the four history weeks, so it learns what normal looks like without being told what failure
looks like.
"""

import numpy as np
import pandas as pd
from rich.table import Table
from sklearn.ensemble import IsolationForest

from netwatch import baseline, data, scoring, thresholds

SEED = 42
MIN_RUN = baseline.MIN_RUN
# The forest flags readings stranger than all but this share of its own training history, which
# keeps ordinary noise from paging anyone.
QUANTILE = 0.005
FEATURES = ["util_dev", "error_dev", "discard_dev", "rx_dev"]


def features(frame: pd.DataFrame, learned: pd.DataFrame, own_rx: pd.Series) -> pd.DataFrame:
    """Per-interface features: how far from its baseline, plus errors, discards, and rx drift."""
    frame = baseline.zscores(frame, learned)
    # Errors and discards are scaled by what's normal for the interface, so the background
    # trickle every healthy port has doesn't look like a signal.
    frame["util_dev"] = frame["util_pct_z"]
    frame["error_dev"] = frame["errors_z"]
    frame["discard_dev"] = frame["discards_z"]
    key = frame["device"] + "|" + frame["interface"]
    frame["rx_dev"] = frame["rx_power_dbm"] - key.map(own_rx)
    return frame


def score(samples: pd.DataFrame, learned: pd.DataFrame | None = None) -> pd.DataFrame:
    """Train on history, then score and flag the evaluation week."""
    learned = baseline.learn(samples) if learned is None else learned
    history = samples[samples["ts"] < data.EVAL_START]
    own_rx = history.groupby(history["device"] + "|" + history["interface"])[
        "rx_power_dbm"
    ].median()
    train = features(history, learned, own_rx).dropna(subset=FEATURES)
    forest = IsolationForest(n_estimators=100, max_samples=256, random_state=SEED)
    forest.fit(train[FEATURES])

    reference = train[FEATURES].sample(20_000, random_state=SEED)
    cutoff = np.quantile(forest.decision_function(reference), QUANTILE)

    week = samples[samples["ts"] >= data.EVAL_START].reset_index(drop=True)
    week = features(week, learned, own_rx)
    ready = week[FEATURES].notna().all(axis=1)
    week["forest_score"] = np.nan
    week.loc[ready, "forest_score"] = forest.decision_function(week.loc[ready, FEATURES])
    flagged = week["forest_score"] < cutoff
    week["flag"] = data.sustained(week, flagged, MIN_RUN)
    return week


def main() -> None:
    samples = data.load_samples()
    learned = baseline.learn(samples)
    base = baseline.score(samples, learned)
    forest = score(samples, learned)
    events = scoring.load_events()
    alerts, _ = thresholds.build_alerts(samples)
    static = thresholds.score(alerts, events)["first"]
    out = data.console()

    first_base = scoring.first_detection(events, base[base["flag"]])
    first_forest = scoring.first_detection(events, forest[forest["flag"]])
    labels = events[events["is_problem"] == 1].drop_duplicates("event_id").set_index("event_id")
    table = Table(title="When each approach first noticed each real problem")
    table.add_column("Problem")
    table.add_column("Static rules")
    table.add_column("Baseline")
    table.add_column("Isolation Forest")
    for event_id, row in labels.iterrows():
        cells = [
            data.fmt(found[event_id]) if event_id in found else "missed"
            for found in (static, first_base, first_forest)
        ]
        table.add_row(row["label"], *cells)
    out.print(table)

    merged = base[["ts", "device", "interface", "flag"]].merge(
        forest[["ts", "device", "interface", "flag"]],
        on=["ts", "device", "interface"],
        suffixes=("_base", "_forest"),
    )
    both = int((merged["flag_base"] & merged["flag_forest"]).sum())
    only_base = int((merged["flag_base"] & ~merged["flag_forest"]).sum())
    only_forest = int((~merged["flag_base"] & merged["flag_forest"]).sum())
    out.print(
        f"Flagged samples: {both} by both, {only_base} by the baseline only, "
        f"{only_forest} by the forest only."
    )
    optic = labels[labels["onset"] == "gradual"].index[0]
    if optic in first_forest and optic in static:
        hours = (static[optic] - first_forest[optic]) / pd.Timedelta(hours=1)
        out.print(f"The forest flagged the slow-burn optic {hours:.0f} hours before static rules.")


if __name__ == "__main__":
    main()
