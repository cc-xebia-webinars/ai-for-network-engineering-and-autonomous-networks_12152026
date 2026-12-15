"""Shared plumbing: paths, the time grid, the inventory, and loading the clean samples.

Every command calls `load_samples()`, which builds the database and the clean `samples` table
quietly the first time it's needed, so nothing here prints. Output belongs to each module's
`main()`.
"""

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from rich.console import Console

from netwatch import fabric

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "telemetry.db"
OUTPUT_DIR = ROOT / "output"
SITE = "dc1"

# Four weeks of history for learning what's normal, then the week we judge.
HISTORY_START = datetime(2026, 10, 5, tzinfo=UTC)
EVAL_START = datetime(2026, 11, 2, tzinfo=UTC)
END = datetime(2026, 11, 9, tzinfo=UTC)
STEP_SECONDS = 300
STEPS = int((END - HISTORY_START).total_seconds() // STEP_SECONDS)

_ISO = "%Y-%m-%dT%H:%M:%SZ"
_UNIT_SUFFIX = re.compile(r"\.\d+$")
_SHORT_ETH = re.compile(r"^eth(?:ernet)?", re.IGNORECASE)


def console() -> Console:
    """A console that stays within 100 columns so output fits on a shared screen."""
    return Console(width=100)


def normalize_interface(name: str) -> str:
    """Map the spellings different pollers use onto the inventory's port names."""
    name = _UNIT_SUFFIX.sub("", name.strip())
    return _SHORT_ETH.sub("Ethernet", name)


def inventory() -> pd.DataFrame:
    """Both ends of every dc1 link, one row per interface."""
    return pd.DataFrame(fabric.interfaces(SITE))


def parse_ts(values: pd.Series) -> pd.Series:
    return pd.to_datetime(values, format=_ISO, utc=True)


def parse_time(text: str) -> pd.Timestamp:
    """Accept a date or a date and time, always read as UTC."""
    try:
        stamp = pd.Timestamp(text)
    except ValueError as error:
        raise ValueError(f"Can't read {text!r} as a UTC date or time.") from error
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


def fmt(ts: pd.Timestamp) -> str:
    return ts.strftime("%a %d %b %H:%M")


def connect() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH)


def ensure_db() -> None:
    if not DB_PATH.exists():
        from netwatch import seed

        seed.build()


def ensure_samples() -> None:
    """Build the raw database and the clean samples table if either is missing."""
    ensure_db()
    conn = connect()
    try:
        found = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'samples'"
        ).fetchone()
    finally:
        conn.close()
    if not found:
        from netwatch import readiness

        readiness.build_samples()


def load_samples() -> pd.DataFrame:
    """The clean samples, sorted by interface and time, with a UTC timestamp column."""
    ensure_samples()
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    try:
        samples = pd.read_sql("SELECT * FROM samples", conn)
    finally:
        conn.close()
    samples["ts"] = parse_ts(samples["ts"])
    return samples.sort_values(["device", "interface", "ts"], ignore_index=True)


def hour_of_week(ts: pd.Series) -> pd.Series:
    """0 is Monday 00:00 to 01:00 and 167 is Sunday 23:00 to 24:00."""
    return ts.dt.day_of_week * 24 + ts.dt.hour


def sustained(samples: pd.DataFrame, flag: pd.Series, min_run: int) -> pd.Series:
    """Keep a flag only when it holds for at least `min_run` consecutive samples.

    One odd reading is noise, and a person wouldn't act on it. Samples must be sorted by
    interface and time, with the empty samples still present so a gap breaks a run.
    """
    interface = samples["device"] + "|" + samples["interface"]
    new_run = (flag != flag.shift()) | (interface != interface.shift())
    run_length = flag.groupby(new_run.cumsum()).transform("size")
    return flag & (run_length >= min_run)
