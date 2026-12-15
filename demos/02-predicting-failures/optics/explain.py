"""Explain the model, then rank the fleet for the week of Monday 2 November 2026.

First it shows which features the model leans on, measured honestly on the test period. Then
it trains on everything we can label, scores every optic on Sunday 1 November, and writes the
top 20 with plain-English reasons to `output/replace-this-week.csv` and to the `risk_ranking`
table, which the MCP server reads.
"""

import math
import sqlite3

import numpy as np
import pandas as pd
from rich.console import Console
from rich.table import Table
from sklearn.inspection import permutation_importance

from optics.common import DB_PATH, OUTPUT, SCORING_DAY, day_date
from optics.data import Panel, load_panel
from optics.features import FEATURES, build
from optics.train import labeled, make_model, time_split

TOP_N = 20

FEATURE_MEANING = {
    "rx_slope_7d": "received power trend, last 7 days",
    "rx_slope_14d": "received power trend, last 14 days",
    "rx_margin_db": "headroom above the low-power alarm",
    "rx_drop_14d": "received power change over 14 days",
    "bias_drift_pct": "laser bias against its own normal",
    "temp_max_7d": "hottest reading in 7 days",
    "temp_rise_c": "temperature against its own normal",
    "fec_trend": "growth in corrected FEC errors",
    "fec_level": "typical corrected FEC errors",
    "uncorrected_7d": "uncorrected FEC errors this week",
    "model_code": "optic model",
    "lot_code": "manufacturing lot",
    "age_days": "days since installation",
}


def importance_table(frame: pd.DataFrame) -> list[tuple[str, float]]:
    """Permutation importance on the test period: how much worse the model gets when one
    feature is shuffled. It's measured on data the model hasn't seen, so it can't reward
    memorizing."""
    train, test = time_split(frame)
    model = make_model().fit(train[FEATURES], train["label"])
    # Every failing row, plus a sample of healthy rows, keeps this under a few seconds.
    rng = np.random.default_rng(0)
    healthy = test[test["label"] == 0]
    sample = pd.concat([test[test["label"] == 1], healthy.sample(8000, random_state=0)])
    sample = sample.iloc[rng.permutation(len(sample))]
    result = permutation_importance(
        model,
        sample[FEATURES],
        sample["label"],
        scoring="average_precision",
        n_repeats=3,
        random_state=0,
    )
    ranked = sorted(zip(FEATURES, result.importances_mean, strict=True), key=lambda t: -t[1])
    return [(name, float(value)) for name, value in ranked]


def suspect_lots(panel: Panel) -> dict[tuple[str, str], float]:
    """Lots that have failed at least 2.5 times as often as the fleet, from history alone."""
    optics = panel.optics.assign(failed=~np.isnan(panel.failure_day))
    fleet_rate = optics["failed"].mean()
    grouped = optics.groupby(["model", "lot"])["failed"].agg(["mean", "size"])
    bad = grouped[(grouped["mean"] >= 2.5 * fleet_rate) & (grouped["size"] >= 30)]
    return {key: float(row["mean"] / fleet_rate) for key, row in bad.iterrows()}


def reasons(row: pd.Series, optic: pd.Series, lots: dict) -> list[str]:
    """Up to three plain-English reasons, each one a reading the engineer can check."""
    found: list[tuple[float, str]] = []
    if row["rx_drop_14d"] <= -1.0:
        found.append((-row["rx_drop_14d"], f"rx down {-row['rx_drop_14d']:.1f} dB in 14 days"))
    if row["rx_margin_db"] <= 3.0:
        found.append(
            (3.0 - row["rx_margin_db"], f"rx only {row['rx_margin_db']:.1f} dB above its low alarm")
        )
    if row["bias_drift_pct"] >= 8:
        found.append(
            (row["bias_drift_pct"] / 8, f"bias {row['bias_drift_pct']:.0f}% above its own normal")
        )
    if row["temp_rise_c"] >= 2.5:
        found.append(
            (
                row["temp_rise_c"] / 2.5,
                f"running {row['temp_rise_c']:.1f} C hotter than its own normal",
            )
        )
    growth = math.exp(row["fec_trend"] * 14)
    if growth >= 3:
        found.append((math.log(growth), f"corrected FEC errors up {growth:.0f}x in 14 days"))
    if row["uncorrected_7d"] > 0:
        found.append((9.0, "uncorrected FEC errors in the last 7 days"))
    key = (optic["model"], optic["lot"])
    if key in lots:
        found.append(
            (1.0, f"{key[0]} lot {key[1]} has failed {lots[key]:.0f}x more than the fleet")
        )
    found.sort(key=lambda t: -t[0])
    return [text for _, text in found[:3]] or ["no single reading stands out"]


def rank_fleet(frame: pd.DataFrame, panel: Panel) -> pd.DataFrame:
    """Train on every labeled day, then score every optic that reported on the last day."""
    train = labeled(frame)
    model = make_model().fit(train[FEATURES], train["label"])
    today = frame[frame["day"] == SCORING_DAY].copy()
    today["risk"] = model.predict_proba(today[FEATURES])[:, 1]
    # Ties would make the order depend on row order, so break them by optic id.
    today = today.sort_values(["risk", "optic_id"], ascending=[False, True]).head(TOP_N)
    lots = suspect_lots(panel)
    optics = panel.optics.set_index("optic_id")
    out = []
    for rank, (_, row) in enumerate(today.iterrows(), start=1):
        optic = optics.loc[row["optic_id"]]
        out.append(
            {
                "rank": rank,
                "optic_id": row["optic_id"],
                "risk_score": round(float(row["risk"]), 3),
                "model": optic["model"],
                "lot": optic["lot"],
                "site": optic["site"],
                "device": optic["device"],
                "port": optic["port"],
                "link_type": optic["link_type"],
                "reasons": "; ".join(reasons(row, optic, lots)),
            }
        )
    return pd.DataFrame(out)


def save(ranking: pd.DataFrame) -> None:
    OUTPUT.mkdir(exist_ok=True)
    ranking.to_csv(OUTPUT / "replace-this-week.csv", index=False)
    conn = sqlite3.connect(DB_PATH)
    try:
        ranking.assign(as_of=day_date(SCORING_DAY).isoformat()).to_sql(
            "risk_ranking", conn, if_exists="replace", index=False
        )
    finally:
        conn.close()


def main() -> None:
    console = Console()
    panel = load_panel()
    frame = build(panel)

    table = Table(title="What the model leans on (permutation importance, test period)")
    table.add_column("Feature")
    table.add_column("Means")
    table.add_column("Drop in score", justify="right")
    for name, value in importance_table(frame)[:6]:
        table.add_row(name, FEATURE_MEANING[name], f"{value:.3f}")
    console.print(table)

    ranking = rank_fleet(frame, panel)
    save(ranking)
    week = day_date(SCORING_DAY + 1)
    top = Table(title=f"Replace this week: top 10 for the week of {week:%A %d %B %Y}")
    top.add_column("#", justify="right")
    top.add_column("Optic")
    top.add_column("Risk", justify="right")
    top.add_column("Why")
    for _, r in ranking.head(10).iterrows():
        top.add_row(
            str(r["rank"]),
            r["optic_id"],
            f"{r['risk_score']:.3f}",
            r["reasons"].replace("; ", "\n"),
        )
    console.print(top)
    console.print(f"Top {TOP_N} saved to output/replace-this-week.csv and the risk_ranking table.")


if __name__ == "__main__":
    main()
