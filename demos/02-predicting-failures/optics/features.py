"""Turn raw daily readings into features, one row per optic per day, and attach the label.

Every feature uses only readings up to and including its own day, so a row never knows
anything the operations team couldn't have known that evening. Each one matches a physical way
that an optic dies, and the comments say which.
"""

import numpy as np
import pandas as pd

from optics.common import DAYS, HORIZON, LAST_LABELED_DAY, START
from optics.data import Panel, load_panel, windows

FEATURES = [
    "rx_slope_7d",
    "rx_slope_14d",
    "rx_margin_db",
    "rx_drop_14d",
    "bias_drift_pct",
    "temp_max_7d",
    "temp_rise_c",
    "fec_trend",
    "fec_level",
    "uncorrected_7d",
    "model_code",
    "lot_code",
    "age_days",
]
CATEGORICAL = ["model_code", "lot_code"]


def _slope(x: np.ndarray, size: int) -> np.ndarray:
    """Least-squares slope per day over the last `size` days."""
    w = windows(x, size)
    t = np.arange(size) - (size - 1) / 2
    centered = w - w.mean(axis=2, keepdims=True)
    return (centered * t).sum(axis=2) / (t**2).sum()


def _lag(x: np.ndarray, days: int) -> np.ndarray:
    """The same series `days` days earlier. The first days have nothing earlier, so NaN."""
    return np.concatenate([np.full((x.shape[0], days), np.nan), x[:, :-days]], axis=1)


def build(panel: Panel | None = None) -> pd.DataFrame:
    """One row per optic per day with a reading, with features and the 14-day label."""
    panel = panel or load_panel()
    v = panel.values
    optics = panel.optics
    rx, bias, temp = v["rx_power_dbm"], v["tx_bias_ma"], v["temperature_c"]

    # A dirty or damaged connector costs light slowly, then quickly. The slope over two window
    # lengths separates a steady decline from a one-day dip, and the margin says how close
    # the optic is to the alarm the rule already uses.
    rx_slope_7d = _slope(rx, 7)
    rx_slope_14d = _slope(rx, 14)
    rx_now = windows(rx, 3).mean(axis=2)
    rx_margin = windows(rx, 7).mean(axis=2) - optics["rx_low_warn_dbm"].to_numpy()[:, None]
    rx_drop_14d = rx_now - _lag(rx_now, 14)

    # An aging laser needs more bias current to hold the same output, and it runs hotter doing
    # so. Comparing with the optic's own median from a week earlier, so the decline can't hide
    # in its own baseline, removes the differences between one optic and another.
    bias_normal = _lag(np.median(windows(bias, 30), axis=2), 7)
    bias_drift = (windows(bias, 7).mean(axis=2) - bias_normal) / bias_normal * 100
    temp_max = np.fmax.reduce(windows(temp, 7), axis=2)
    temp_rise = temp_max - _lag(np.median(windows(temp, 30), axis=2), 7)

    # Error correction hides trouble until it runs out of headroom, so the corrected count grows
    # first. Working in logs makes a 3x rise look the same on a quiet optic and a busy one.
    log_fec = np.log1p(v["fec_corrected"])
    fec_trend = _slope(log_fec, 14)
    fec_level = windows(log_fec, 7).mean(axis=2)

    # Uncorrected errors mean frames are already being lost, which is the last warning.
    uncorrected = np.fmax.reduce(windows(v["fec_uncorrected"], 7), axis=2) > 0

    n = len(optics)
    day = np.broadcast_to(np.arange(DAYS), (n, DAYS))
    model_code = np.broadcast_to(
        optics["model"].astype("category").cat.codes.to_numpy()[:, None], (n, DAYS)
    )
    lot_code = np.broadcast_to(
        optics["lot"].astype("category").cat.codes.to_numpy()[:, None], (n, DAYS)
    )
    install = pd.to_datetime(optics["install_date"]).dt.date.to_numpy()
    install_day = np.array([(d - START).days for d in install])
    age = day - install_day[:, None]

    fail = panel.failure_day[:, None]
    # The label is 1 when the optic fails inside the next 14 days. Days too close to the end of
    # the data stay unlabeled, because we can't see far enough ahead to know.
    label = ((fail > day) & (fail <= day + HORIZON)).astype(float)
    label[day > LAST_LABELED_DAY] = np.nan

    columns = {
        "rx_slope_7d": rx_slope_7d,
        "rx_slope_14d": rx_slope_14d,
        "rx_margin_db": rx_margin,
        "rx_drop_14d": rx_drop_14d,
        "bias_drift_pct": bias_drift,
        "temp_max_7d": temp_max,
        "temp_rise_c": temp_rise,
        "fec_trend": fec_trend,
        "fec_level": fec_level,
        "uncorrected_7d": uncorrected.astype(float),
        "model_code": model_code,
        "lot_code": lot_code,
        "age_days": age,
        "label": label,
        "failure_day": np.broadcast_to(fail, (n, DAYS)),
        "day": day,
        "row": np.broadcast_to(np.arange(n)[:, None], (n, DAYS)),
    }
    mask = panel.present
    frame = pd.DataFrame({name: np.asarray(col)[mask] for name, col in columns.items()})
    frame["optic_id"] = np.asarray(panel.ids)[frame["row"].to_numpy()]
    return frame
