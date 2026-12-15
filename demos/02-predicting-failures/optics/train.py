"""Train the failure model and evaluate it twice: the easy way, and the honest way.

A random split mixes days from the same optic into both halves, so the model gets to "predict"
the days between ones it has already seen. A time split trains on the past and tests on the
future, which is the only situation the model will ever face.
"""

import numpy as np
import pandas as pd
from rich.console import Console
from rich.panel import Panel as RichPanel
from rich.table import Table
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score
from sklearn.model_selection import train_test_split

from optics import rule
from optics.common import HORIZON, LAST_LABELED_DAY, LAST_TRAIN_DAY, TRAIN_DAYS
from optics.data import Panel, load_panel
from optics.features import CATEGORICAL, FEATURES, build

SLOTS = 10  # optics the team can replace in a week
# Sundays, so that each list is ready for Monday morning. The last one is the last day whose
# 14-day outcome is fully visible.
SUNDAYS = list(range(123, LAST_LABELED_DAY + 1, 7))


def make_model() -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        max_iter=150,
        learning_rate=0.1,
        max_leaf_nodes=15,
        # Failures are rare, so without a weight the model would learn to say "healthy" always.
        class_weight="balanced",
        categorical_features=CATEGORICAL,
        # The automatic validation split is random, which would leak the future again.
        early_stopping=False,
        random_state=7,
    )


def labeled(frame: pd.DataFrame) -> pd.DataFrame:
    return frame[frame["label"].notna()]


def random_split_ap(frame: pd.DataFrame) -> float:
    data = labeled(frame)
    train, test = train_test_split(
        data, test_size=0.25, random_state=0, stratify=data["label"].to_numpy()
    )
    model = make_model().fit(train[FEATURES], train["label"])
    return float(average_precision_score(test["label"], model.predict_proba(test[FEATURES])[:, 1]))


def time_split(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    data = labeled(frame)
    return data[data["day"] <= LAST_TRAIN_DAY], data[data["day"] >= TRAIN_DAYS]


def weekly_lists(scores: dict[int, np.ndarray], panel: Panel) -> dict:
    """Take the top 10 on each Sunday and see how they did, using the actual failure dates.

    `scores` maps a Sunday to one score per optic, with -inf for optics that aren't eligible.
    An optic we list is replaced, so it can't be listed again the following week.
    """
    replaced: set[int] = set()
    weekly_hits, warnings = [], {}
    for day in SUNDAYS:
        score = scores[day].copy()
        score[list(replaced)] = -np.inf
        order = np.argsort(-score, kind="stable")[:SLOTS]
        picks = [int(i) for i in order if np.isfinite(score[i])]
        replaced.update(picks)
        hits = 0
        for i in picks:
            fday = panel.failure_day[i]
            if day < fday <= day + HORIZON:
                hits += 1
                warnings[i] = int(fday - day)
        weekly_hits.append(hits)
    first, last = SUNDAYS[0] + 1, SUNDAYS[-1] + HORIZON
    failures = int(np.sum((panel.failure_day >= first) & (panel.failure_day <= last)))
    caught = list(warnings.values())
    return {
        "precision_at_10": float(np.mean(weekly_hits)) / SLOTS,
        "weekly_hits": weekly_hits,
        "failures": failures,
        "caught": len(caught),
        "caught_3plus": sum(w >= 3 for w in caught),
        "share_3plus": sum(w >= 3 for w in caught) / failures,
        "median_warning": float(np.median(caught)) if caught else 0.0,
    }


def model_scores(model, frame: pd.DataFrame, panel: Panel) -> dict[int, np.ndarray]:
    scores = {}
    for day in SUNDAYS:
        rows = frame[frame["day"] == day]
        score = np.full(len(panel.optics), -np.inf)
        score[rows["row"].to_numpy()] = model.predict_proba(rows[FEATURES])[:, 1]
        scores[day] = score
    return scores


def evaluate() -> dict:
    panel = load_panel()
    frame = build(panel)
    train, test = time_split(frame)
    model = make_model().fit(train[FEATURES], train["label"])
    time_ap = float(
        average_precision_score(test["label"], model.predict_proba(test[FEATURES])[:, 1])
    )
    severity = rule.rule_severity(panel)
    rule_result = weekly_lists({d: severity[:, d] for d in SUNDAYS}, panel)
    model_result = weekly_lists(model_scores(model, frame, panel), panel)
    # A list drawn with hindsight: the best any ranking could do with 10 slots a week.
    present = panel.present
    perfect = {
        d: np.where(
            present[:, d] & (panel.failure_day > d) & (panel.failure_day <= d + HORIZON),
            1.0,
            -np.inf,
        )
        for d in SUNDAYS
    }
    return {
        "perfect": weekly_lists(perfect, panel),
        "random_ap": random_split_ap(frame),
        "time_ap": time_ap,
        "base_rate": float(test["label"].mean()),
        "train_rows": len(train),
        "test_rows": len(test),
        "model": model_result,
        "rule": rule_result,
        "rule_scored": rule.score(panel),
    }


def main() -> None:
    console = Console()
    r = evaluate()

    console.print(
        RichPanel(
            f"Random split: average precision {r['random_ap']:.2f}\n"
            "Too good to be true. Neighbouring days of the same optic sit on both\n"
            "sides of the split, so the model has already seen most answers.",
            title="The easy test",
            border_style="red",
        )
    )
    console.print(
        RichPanel(
            f"Time split: average precision {r['time_ap']:.2f} "
            f"(a random guess scores {r['base_rate']:.2f})\n"
            f"Trained on the first {TRAIN_DAYS} days, tested on the last 60.",
            title="The honest test",
            border_style="green",
        )
    )

    m, s, best = r["model"], r["rule"], r["perfect"]
    table = Table(title=f"Scored the way operations works: {len(SUNDAYS)} weekly lists of 10")
    table.add_column("Measure")
    table.add_column("Static alarm", justify="right")
    table.add_column("Risk model", justify="right")
    table.add_column("Perfect list", justify="right")
    table.add_row(
        "Weekly precision@10",
        f"{s['precision_at_10']:.0%}",
        f"{m['precision_at_10']:.0%}",
        f"{best['precision_at_10']:.0%}",
    )
    table.add_row(
        f"Caught 3+ days ahead (of {m['failures']})",
        f"{s['caught_3plus']} ({s['share_3plus']:.0%})",
        f"{m['caught_3plus']} ({m['share_3plus']:.0%})",
        f"{best['caught_3plus']} ({best['share_3plus']:.0%})",
    )
    table.add_row(
        "Median warning, days",
        f"{s['median_warning']:g}",
        f"{m['median_warning']:g}",
        f"{best['median_warning']:g}",
    )
    console.print(table)
    console.print(
        "Precision@10: of the 10 optics ranked each Sunday and replaced in the week\n"
        "that starts on Monday, how many fail within 14 days.\n"
        f"(of {m['failures']}): the failures inside the 14-day windows after the "
        f"{len(SUNDAYS)} weekly lists,\n"
        "about 4 new ones per list, so a perfect list tops out at 40%.\n"
        "The alarm's 10 are its most severe open alarms, its best case."
    )


if __name__ == "__main__":
    main()
