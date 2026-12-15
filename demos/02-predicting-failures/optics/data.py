"""Load the readings into one array per metric, with a row per optic and a column per day."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from optics.common import DAYS, START, connect

METRICS = (
    "rx_power_dbm",
    "tx_power_dbm",
    "tx_bias_ma",
    "temperature_c",
    "fec_corrected",
    "fec_uncorrected",
)


@dataclass
class Panel:
    """Daily readings for the whole fleet. A day with no reading, such as after a failure, is NaN."""

    optics: pd.DataFrame  # inventory plus model thresholds, indexed like the arrays' rows
    values: dict[str, np.ndarray]
    failure_day: np.ndarray  # day index of the failure, or NaN if the optic never failed
    signature: np.ndarray

    @property
    def ids(self) -> list[str]:
        return self.optics["optic_id"].tolist()

    @property
    def present(self) -> np.ndarray:
        return ~np.isnan(self.values["rx_power_dbm"])


def load_panel() -> Panel:
    conn = connect()
    try:
        optics = pd.read_sql_query(
            "SELECT o.*, m.rx_low_warn_dbm FROM optics o JOIN models m USING (model)"
            " ORDER BY o.optic_id",
            conn,
        )
        readings = pd.read_sql_query("SELECT * FROM readings", conn)
        failures = pd.read_sql_query("SELECT * FROM failures", conn)
    finally:
        conn.close()

    row_of = {oid: i for i, oid in enumerate(optics["optic_id"])}
    day_of = {(START + pd.Timedelta(days=i)).strftime("%Y-%m-%d"): i for i in range(DAYS)}
    rows = readings["optic_id"].map(row_of).to_numpy()
    days = readings["date"].map(day_of).to_numpy()
    values = {}
    for metric in METRICS:
        array = np.full((len(optics), DAYS), np.nan)
        array[rows, days] = readings[metric].to_numpy(dtype=float)
        values[metric] = array

    failure_day = np.full(len(optics), np.nan)
    signature = np.full(len(optics), "", dtype=object)
    for oid, date, sig in failures[["optic_id", "failure_date", "signature"]].itertuples(
        index=False
    ):
        failure_day[row_of[oid]] = day_of[date]
        signature[row_of[oid]] = sig
    return Panel(optics, values, failure_day, signature)


def windows(x: np.ndarray, size: int) -> np.ndarray:
    """A view of the last `size` days ending on each day. The first days are padded with NaN."""
    padded = np.concatenate([np.full((x.shape[0], size - 1), np.nan), x], axis=1)
    return np.lib.stride_tricks.sliding_window_view(padded, size, axis=1)
