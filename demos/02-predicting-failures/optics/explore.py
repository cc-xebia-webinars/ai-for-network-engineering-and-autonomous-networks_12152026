"""Look at what precedes a failure: one chart, and a failure-rate table by model and lot."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import NullFormatter
from rich.console import Console
from rich.table import Table

from optics.common import OUTPUT, day_date
from optics.data import Panel, load_panel
from optics.rule import alarm_matrix

LOOKBACK = 30
SIGNATURES = {
    "connector": "Dirty or damaged connector",
    "laser_aging": "Laser aging",
    "fec_growth": "Error correction running out",
}
PANELS = (
    ("rx_power_dbm", "Received power (dBm)"),
    ("tx_bias_ma", "Laser bias (mA)"),
    ("temperature_c", "Temperature (C)"),
    ("fec_corrected", "Corrected FEC errors per day\n(log scale)"),
)
FAILING, HEALTHY = "#c2410c", "#64748b"


def pick_examples(panel: Panel) -> dict[str, tuple[int, int]]:
    """For each signature, the earliest failure with a full month of history, and a healthy twin.

    The twin is an optic of the same model that never failed and never tripped the static alarm,
    so the comparison shows what normal looks like for that hardware.
    """
    alarms = alarm_matrix(panel).any(axis=1)
    healthy = np.isnan(panel.failure_day) & ~alarms
    examples = {}
    for signature in SIGNATURES:
        candidates = [
            i
            for i in np.argsort(panel.failure_day)
            if panel.signature[i] == signature and panel.failure_day[i] >= LOOKBACK + 6
        ]
        failing = int(candidates[0])
        model = panel.optics.loc[failing, "model"]
        twins = np.flatnonzero(healthy & (panel.optics["model"] == model).to_numpy())
        examples[signature] = (failing, int(twins[0]))
    return examples


def draw(panel: Panel, examples: dict[str, tuple[int, int]]) -> None:
    plt.rcParams.update({"font.size": 13})
    fig, axes = plt.subplots(len(PANELS), len(SIGNATURES), figsize=(17, 11), sharex=True)
    x = np.arange(-LOOKBACK, 0)
    for col, (signature, title) in enumerate(SIGNATURES.items()):
        failing, twin = examples[signature]
        fday = int(panel.failure_day[failing])
        window = slice(fday - LOOKBACK, fday)
        for row, (metric, label) in enumerate(PANELS):
            ax = axes[row, col]
            series = panel.values[metric]
            ax.plot(x, series[twin, window], color=HEALTHY, lw=2, label="Healthy, same model")
            ax.plot(x, series[failing, window], color=FAILING, lw=2.5, label="Fails on day 0")
            if metric == "fec_corrected":
                ax.set_yscale("log")
                # Label only the powers of ten, so a narrow range doesn't crowd the axis.
                ax.yaxis.set_minor_formatter(NullFormatter())
            if col == 0:
                ax.set_ylabel(label)
            if row == 0:
                ax.set_title(f"{title}\n{panel.ids[failing]}", fontsize=13)
            for side in ("top", "right"):
                ax.spines[side].set_visible(False)
            ax.grid(alpha=0.25)
    for ax in axes[-1]:
        ax.set_xlabel("Days before failure")
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=2, frameon=False, fontsize=15)
    fig.suptitle("What an optic does in the 30 days before it fails", fontsize=20)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    OUTPUT.mkdir(exist_ok=True)
    fig.savefig(OUTPUT / "failing-vs-healthy.png", dpi=110)
    plt.close(fig)


def main() -> None:
    console = Console()
    panel = load_panel()
    examples = pick_examples(panel)
    draw(panel, examples)
    for signature, (failing, twin) in examples.items():
        fday = day_date(int(panel.failure_day[failing]))
        console.print(
            f"{SIGNATURES[signature]}: {panel.ids[failing]} failed {fday:%d %b}\n"
            f"  healthy twin: {panel.ids[twin]}"
        )

    optics = panel.optics.assign(failed=~np.isnan(panel.failure_day))
    grouped = optics.groupby(["model", "lot"])["failed"].agg(["size", "sum", "mean"])
    table = Table(title="Failures by optic model and manufacturing lot")
    for name in ("Model", "Lot", "Optics", "Failed", "Rate"):
        table.add_column(name, justify="left" if name in ("Model", "Lot") else "right")
    for (model, lot), row in grouped.iterrows():
        rate = f"{row['mean']:.1%}"
        table.add_row(model, lot, str(int(row["size"])), str(int(row["sum"])), rate)
    console.print(table)
    console.print(f"Chart: {(OUTPUT / 'failing-vs-healthy.png').relative_to(OUTPUT.parent)}")


if __name__ == "__main__":
    main()
