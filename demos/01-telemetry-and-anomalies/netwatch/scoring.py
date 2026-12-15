"""Compare detections with the answer key stored next to the telemetry.

Only the demo's own scoring commands use this. The MCP server doesn't import it.
"""

import pandas as pd

from netwatch import data


def load_events() -> pd.DataFrame:
    data.ensure_db()
    conn = data.connect()
    try:
        events = pd.read_sql("SELECT * FROM events", conn)
    finally:
        conn.close()
    for column in ("start_ts", "end_ts"):
        events[column] = data.parse_ts(events[column])
    return events


def in_events(rows: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """The rows that fall inside an event's window on the interface the event is about."""
    ends = rows["end"] if "end" in rows else rows["ts"]
    starts = rows["start"] if "start" in rows else rows["ts"]
    keep = pd.Series(False, index=rows.index)
    for event in events.itertuples():
        keep |= (
            (rows["device"] == event.device)
            & (rows["interface"] == event.interface)
            & (starts < event.end_ts)
            & (ends >= event.start_ts)
        )
    return rows[keep]


def event_ids(rows: pd.DataFrame, events: pd.DataFrame) -> pd.Series:
    """Label each row with the event it belongs to, or an empty string."""
    ends = rows["end"] if "end" in rows else rows["ts"]
    starts = rows["start"] if "start" in rows else rows["ts"]
    found = pd.Series("", index=rows.index)
    for event in events.itertuples():
        hit = (
            (rows["device"] == event.device)
            & (rows["interface"] == event.interface)
            & (starts < event.end_ts)
            & (ends >= event.start_ts)
        )
        found[hit & (found == "")] = event.event_id
    return found


def first_detection(events: pd.DataFrame, detections: pd.DataFrame) -> pd.Series:
    """The earliest detection inside each problem event, by event id. Missed events are absent."""
    problems = events[events["is_problem"] == 1]
    labelled = detections.assign(event=event_ids(detections, problems))
    labelled = labelled[labelled["event"] != ""]
    column = "start" if "start" in labelled else "ts"
    return labelled.groupby("event")[column].min()
