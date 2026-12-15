"""Turn many anomalies into a few incidents, using time and the shape of the network.

    uv run python -m netwatch.correlate

Anomalies from the baseline and the Isolation Forest are merged into runs on each interface.
Runs that start together on devices that are connected (the same device, a direct link, or a
shared neighbor) are one incident, and the device that shows up most often is the probable
root cause. A person gets one ticket to read instead of one alert per port.
"""

import networkx as nx
import pandas as pd
from matplotlib import dates as mdates
from matplotlib import pyplot as plt
from rich.table import Table

from netwatch import baseline, data, detect, fabric, scoring, thresholds

ONSET_WINDOW = pd.Timedelta(minutes=20)  # runs that start this close together belong together
JOIN_GAP = pd.Timedelta(hours=3)  # a degrading link flickers in and out of the flagged state


def anomaly_runs(samples: pd.DataFrame) -> pd.DataFrame:
    """One row per interface and stretch of time that either detector flagged."""
    by_baseline = baseline.score(samples)
    by_forest = detect.score(samples)
    week = by_baseline[["ts", "device", "interface", "flag"]].rename(columns={"flag": "base"})
    week["forest"] = by_forest["flag"].to_numpy()
    for metric in baseline.METRICS:
        week[metric] = by_baseline[f"{metric}_flag"] & by_baseline["flag"]
    week["util_peak"] = by_baseline["util_pct"]
    flagged = week[week["base"] | week["forest"]].copy()

    runs = []
    for (device, interface), rows in flagged.groupby(["device", "interface"]):
        rows = rows.sort_values("ts")
        new_run = rows["ts"].diff().isna() | (rows["ts"].diff() > JOIN_GAP)
        for _, run in rows.groupby(new_run.cumsum()):
            metrics = [m for m in baseline.METRICS if run[m].any()]
            if not metrics and run["forest"].any():
                metrics = ["combination"]
            runs.append(
                {
                    "device": device,
                    "interface": interface,
                    "start": run["ts"].min(),
                    "end": run["ts"].max() + pd.Timedelta(minutes=5),
                    "metrics": ", ".join(metrics),
                    "detector": (
                        "both"
                        if run["base"].any() and run["forest"].any()
                        else "baseline"
                        if run["base"].any()
                        else "forest"
                    ),
                    "peak_util": round(float(run["util_peak"].max()), 1),
                }
            )
    return pd.DataFrame(
        runs,
        columns=["device", "interface", "start", "end", "metrics", "detector", "peak_util"],
    )


def _related(graph: nx.Graph, a: str, b: str) -> bool:
    return a == b or graph.has_edge(a, b) or any(True for _ in nx.common_neighbors(graph, a, b))


def build_incidents(runs: pd.DataFrame) -> pd.DataFrame:
    """Group runs that start together on connected devices, and name a probable root cause."""
    graph = fabric.graph(data.SITE)
    groups: list[list[int]] = []
    for i, run in runs.sort_values("start").iterrows():
        for members in groups:
            first = runs.loc[members[0]]
            close = abs(run["start"] - first["start"]) <= ONSET_WINDOW
            if close and any(
                _related(graph, run["device"], runs.loc[m, "device"]) for m in members
            ):
                members.append(i)
                break
        else:
            groups.append([i])

    incidents = []
    for members in groups:
        part = runs.loc[members]
        counts = part["device"].value_counts()
        root = counts.index[0]
        if len(part) == 1 or counts.iloc[0] == 1:
            root = part.sort_values("start").iloc[0]["device"]
        metrics = set(", ".join(part["metrics"]).split(", "))
        if "rx_power_dbm" in metrics:
            kind = "Optical signal getting weaker, with errors"
        elif metrics & {"errors", "discards"}:
            kind = "Errors and discards on many links at once"
        elif "util_pct" in metrics:
            kind = "Traffic far above normal for the time of week"
        else:
            kind = "Unusual combination of metrics"
        if len(part) == 1:
            where = f"{root} {part.iloc[0]['interface']}"
        else:
            where = f"{root} ({counts[root]} of {len(part)} anomalous interfaces)"
        incidents.append(
            {
                "start": part["start"].min(),
                "end": part["end"].max(),
                "summary": kind,
                "probable_root_cause": where,
                "root_device": root,
                "interfaces": len(part),
                "devices": ", ".join(sorted(set(part["device"]))),
                "metrics": ", ".join(sorted(metrics)),
            }
        )
    table = pd.DataFrame(incidents).sort_values("start", ignore_index=True)
    table.insert(0, "incident", [f"INC-{n}" for n in range(1, len(table) + 1)])
    return table


def match_runs(runs: pd.DataFrame, incidents: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Label each run with the real problem it overlaps, so incidents can be scored."""
    problems = events[events["is_problem"] == 1]
    runs = runs.assign(event=scoring.event_ids(runs, problems))
    runs["incident"] = ""
    for item in incidents.itertuples():
        inside = (
            runs["device"].isin(item.devices.split(", "))
            & (runs["start"] >= item.start - ONSET_WINDOW)
            & (runs["start"] <= item.start + ONSET_WINDOW)
        )
        runs.loc[inside & (runs["incident"] == ""), "incident"] = item.incident
    return runs


def plot_timeline(alerts: pd.DataFrame, incidents: pd.DataFrame, labels: pd.Series):
    fig, (top, bottom) = plt.subplots(
        2, 1, figsize=(13, 7.5), sharex=True, gridspec_kw={"height_ratios": [2, 1.4]}
    )
    hourly = alerts.set_index(alerts["start"].dt.tz_localize(None))["real"].resample("h")
    real = hourly.sum()
    total = hourly.size()
    top.bar(real.index, real, width=1 / 26, align="edge", color="#1f77b4", label="Real problem")
    top.bar(
        real.index,
        total - real,
        width=1 / 26,
        align="edge",
        bottom=real,
        color="#d62728",
        label="False positive",
    )
    top.set_ylabel("Static alerts per hour", fontsize=14)
    top.set_title(f"{len(alerts)} static alerts became {len(incidents)} incidents", fontsize=17)
    top.legend(fontsize=13, loc="upper right")
    # Gray keeps the incident bars from borrowing the meaning of the top panel's colors.
    top.set_ylim(0, total.max() * 1.12)
    for i, item in incidents.iterrows():
        start = item["start"].tz_localize(None)
        end = max(item["end"].tz_localize(None), start + pd.Timedelta(hours=2))
        bottom.barh(i, end - start, left=start, color="#5f6b7a", height=0.3)
        bottom.text(
            start,
            i - 0.2,
            f"{item['incident']}: {item['probable_root_cause']}",
            va="bottom",
            fontsize=13,
        )
    bottom.set_yticks(range(len(incidents)), incidents["incident"], fontsize=13)
    bottom.set_ylim(len(incidents) - 0.4, -0.9)
    bottom.set_xlim(pd.Timestamp("2026-11-02"), pd.Timestamp("2026-11-09"))
    bottom.xaxis.set_major_locator(mdates.DayLocator())
    bottom.xaxis.set_major_formatter(mdates.DateFormatter("%a %d"))
    bottom.tick_params(axis="x", labelsize=13)
    for axis in (top, bottom):
        axis.grid(alpha=0.25)
    fig.tight_layout()
    data.OUTPUT_DIR.mkdir(exist_ok=True)
    path = data.OUTPUT_DIR / "incident-timeline.png"
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return path


def compare(samples: pd.DataFrame) -> dict:
    """Everything the side-by-side table and the tests need, in one place."""
    events = scoring.load_events()
    alerts, _ = thresholds.build_alerts(samples)
    static = thresholds.score(alerts, events)
    runs = anomaly_runs(samples)
    incidents = build_incidents(runs)
    matched = match_runs(runs, incidents, events)
    problems = events[events["is_problem"] == 1]["event_id"].nunique()
    found = matched[matched["event"] != ""].groupby("incident")["event"].agg(set)
    real_incidents = int(sum(1 for i in incidents["incident"] if i in found.index))
    first = scoring.first_detection(events, runs.assign(ts=runs["start"]).drop(columns="start"))
    return {
        "events": events,
        "alerts": alerts,
        "static": static,
        "runs": runs,
        "incidents": incidents,
        "real_incidents": real_incidents,
        "problems": problems,
        "first": first,
    }


def main() -> None:
    samples = data.load_samples()
    result = compare(samples)
    static, incidents = result["static"], result["incidents"]
    out = data.console()

    table = Table(title="Incidents", show_lines=True)
    table.add_column("ID", width=6)
    table.add_column("Window (UTC)", width=26)
    table.add_column("What", width=24)
    table.add_column("Probable root cause", width=34)
    for item in incidents.itertuples():
        table.add_row(
            item.incident,
            f"{data.fmt(item.start)} to\n{data.fmt(item.end)}",
            item.summary,
            item.probable_root_cause,
        )
    out.print(table)

    gradual = result["events"][result["events"]["onset"] == "gradual"]["event_id"].iloc[0]
    aiops_first = result["first"].get(gradual)
    static_first = static["first"].get(gradual)
    summary = Table(title="Static rules vs AIOps, same week")
    summary.add_column("")
    summary.add_column("Static rules", justify="right")
    summary.add_column("AIOps", justify="right")
    summary.add_row(
        "What a person reads", f"{static['alerts']} alerts", f"{len(incidents)} incidents"
    )
    summary.add_row(
        "Real problems found",
        f"{len(static['found'])} of {static['problems']}",
        f"{result['real_incidents']} of {result['problems']}",
    )
    summary.add_row(
        "False positives", str(static["false"]), str(len(incidents) - result["real_incidents"])
    )
    summary.add_row("Slow-burn first noticed", data.fmt(static_first), data.fmt(aiops_first))
    lead = (static_first - aiops_first) / pd.Timedelta(hours=1)
    summary.add_row("Lead time on the slow-burn", "", f"{lead:.0f} hours earlier")
    out.print(summary)

    labels = result["events"].set_index("event_id")["label"]
    alerts = result["alerts"].assign(
        real=lambda a: (
            scoring.event_ids(a, result["events"][result["events"]["is_problem"] == 1]) != ""
        )
    )
    alerts["real"] = alerts["real"].astype(int)
    path = plot_timeline(alerts, incidents, labels)
    out.print(f"Chart: {path}")


if __name__ == "__main__":
    main()
