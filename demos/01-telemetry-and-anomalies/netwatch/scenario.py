"""The script for the sample weeks: what happens, when, and which data problems get planted.

This is a plain data module that only the generator and the scoring code use. Nothing the MCP
server returns is derived from it.
"""

from datetime import UTC, datetime

SEED = 20261102


def at(month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


# Every night, in history and in the evaluation week, the app tier's uplinks carry a backup.
NIGHTLY_BACKUP = {
    "leaves": (3, 4),
    "start_hour": 1.0,
    "end_hour": 2.5,
    "util_pct": 85.0,
    "util_sd": 2.0,
}

# A line card failing on one spine, which hurts every port that faces it.
LINE_CARD_FAULT = {
    "device": "dc1-spine2",
    "start": at(11, 3, 21, 40),
    "end": at(11, 3, 22, 20),
    "errors": (250, 450),
    "discards": (600, 900),
}

# An optic that slowly fades, then starts to corrupt frames a day later.
SLOW_OPTIC = {
    "device": "dc1-leaf4",
    "interface": "Ethernet1/49",
    "start": at(11, 3),
    "errors_start": at(11, 4),
    "rx_start_dbm": -2.5,
    "rx_loss_db": 7.5,  # the total loss when the quadratic drift reaches the point below
    "rx_loss_hours": 102.0,
    "errors_peak": 60.0,
    "errors_peak_hours": 92.0,
}

# A backup nobody scheduled: well under the 80% rule, far above normal for a Thursday afternoon.
UNUSUAL_BACKUP = {
    "leaf": 3,
    "start": at(11, 5, 14),
    "end": at(11, 5, 15, 30),
    "util_pct": 75.0,
    "util_sd": 1.5,
}

# Planted data problems.
COLLECTION_GAP = {"start": at(11, 4, 11, 20), "end": at(11, 4, 12)}
COUNTER_RESET = {"device": "dc1-spine1", "at": at(11, 1, 9, 32)}
CLOCK_SKEW = {"device": "dc1-leaf6", "minutes": 7}
UNIT_SUFFIX_LEAVES = (5, 6)  # vendor B reports et-0/0/48.0
SHORT_NAME_LEAVES = (2,)  # an older poller reports Eth1/49
