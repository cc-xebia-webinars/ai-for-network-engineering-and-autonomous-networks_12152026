"""Paths and calendar facts that every module shares."""

import sqlite3
from datetime import date, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT / "data" / "optics.db"
OUTPUT = PROJECT / "output"
POLICY_PATH = PROJECT / "docs" / "maintenance-policy.md"

# Readings run for 180 UTC days, from Wednesday 6 May to Sunday 1 November 2026.
START = date(2026, 5, 6)
DAYS = 180
LAST_DAY = DAYS - 1

# We ask "does it fail in the next 14 days?", and nobody can see 14 days past the last reading.
HORIZON = 14
LAST_LABELED_DAY = LAST_DAY - HORIZON

# The time split: train on the first 120 days, test on the last 60. Training rows stop 14 days
# early so that no label looks into the test period.
TRAIN_DAYS = 120
LAST_TRAIN_DAY = TRAIN_DAYS - 1 - HORIZON

# Monday 2 November 2026 is the week we plan, using readings through Sunday 1 November.
SCORING_DAY = LAST_DAY


def day_date(day: int) -> date:
    return START + timedelta(days=int(day))


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    """Open the sample database read-only, building it first if this checkout has none yet."""
    if not path.exists():
        # Imported here so that nothing but a first run pays for the generator.
        from optics import seed

        seed.build(path)
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn
