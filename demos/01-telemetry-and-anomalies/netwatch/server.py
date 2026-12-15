"""Netwatch: a read-only MCP server over the dc1 fabric's cleaned telemetry.

It gives an assistant what an engineer would have in a monitoring system: the inventory, the
links, the metrics for any interface and time range, the anomalies the learned baseline and the
Isolation Forest found, and the incidents those anomalies correlate into. Everything comes from
the clean `samples` table, which is built quietly on first use. Nothing here writes data.

Claude Code starts it from `.mcp.json` with `uv run python -m netwatch.server`. A server that
speaks over stdio must never print, because stdout carries the protocol.
"""

import sqlite3
from functools import cache

import pandas as pd
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from netwatch import correlate, data, fabric

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)
RAW_LIMIT = pd.Timedelta(hours=6)  # up to this long, return every 5-minute sample
MAX_RANGE = pd.Timedelta(days=8)

server = MCPServer(
    name="netwatch",
    instructions=(
        "Read-only telemetry for the dc1 fabric: 5-minute samples of utilization, errors, "
        "discards, and optical rx power for every fabric interface, in UTC. The data covers "
        "Monday 5 October to Sunday 8 November 2026. Anomalies and incidents cover the week "
        "of 2 to 8 November, judged against the four weeks before it."
    ),
)


@cache
def _samples() -> pd.DataFrame:
    """Load the clean samples once. Opening happens read-only, after any silent build."""
    return data.load_samples()


@cache
def _runs() -> pd.DataFrame:
    return correlate.anomaly_runs(_samples())


@cache
def _incidents() -> pd.DataFrame:
    return correlate.build_incidents(_runs())


def _device(name: str) -> str:
    known = [d.name for d in fabric.devices(data.SITE)]
    if name not in known:
        raise ToolError(f"Unknown device {name!r}. Devices: {', '.join(known)}.")
    return name


def _window(start: str, end: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    try:
        first, last = data.parse_time(start), data.parse_time(end)
    except ValueError as error:
        raise ToolError(f"{error} Use a format such as 2026-11-03 or 2026-11-03T21:00.") from error
    if last <= first:
        raise ToolError("The end must be after the start.")
    if last - first > MAX_RANGE:
        raise ToolError("Ask for at most 8 days at a time.")
    return first, last


def _text(value: pd.Timestamp) -> str:
    return value.strftime("%Y-%m-%dT%H:%MZ")


@server.tool(annotations=READ_ONLY)
def list_devices() -> list[dict]:
    """List the dc1 devices with their role, vendor, and fabric interfaces."""
    inventory = data.inventory()
    found = []
    for device in fabric.devices(data.SITE):
        ports = inventory[inventory["device"] == device.name]
        found.append(
            {
                "device": device.name,
                "role": device.role,
                "vendor": device.vendor,
                "interfaces": ports["interface"].tolist(),
            }
        )
    return found


@server.tool(annotations=READ_ONLY)
def topology() -> list[dict]:
    """List every fabric link with both ends, so you can see which ports face each other."""
    return [
        {
            "a": link.a,
            "a_interface": link.a_port,
            "b": link.b,
            "b_interface": link.b_port,
            "speed_gbps": link.speed_gbps,
        }
        for link in fabric.links(data.SITE)
    ]


@server.tool(annotations=READ_ONLY)
def interface_metrics(device: str, interface: str, start: str, end: str) -> dict:
    """Metrics for one interface between two UTC times (dates or YYYY-MM-DDTHH:MM).

    Ranges up to 6 hours return every 5-minute sample. Longer ranges return hourly rows with
    mean and peak utilization, summed errors and discards, and mean rx power. Interface names
    may be short or long, such as Eth1/49 or Ethernet1/49. Empty values mean the collector
    had no reading.
    """
    device = _device(device)
    port = data.normalize_interface(interface)
    ports = data.inventory().query("device == @device")["interface"].tolist()
    if port not in ports:
        raise ToolError(f"{device} has no interface {interface!r}. Interfaces: {', '.join(ports)}.")
    first, last = _window(start, end)
    samples = _samples()
    rows = samples[
        (samples["device"] == device)
        & (samples["interface"] == port)
        & (samples["ts"] >= first)
        & (samples["ts"] < last)
    ]
    if rows.empty:
        raise ToolError("No samples in that range. Data runs from 2026-10-05 to 2026-11-08.")

    if last - first <= RAW_LIMIT:
        resolution, table = "5 minutes", rows
        table = table.assign(time=table["ts"].map(_text))[
            ["time", "util_pct", "errors", "discards", "rx_power_dbm"]
        ]
    else:
        resolution = "1 hour"
        hourly = rows.set_index("ts").resample("h")
        table = pd.DataFrame(
            {
                "util_mean_pct": hourly["util_pct"].mean(),
                "util_max_pct": hourly["util_pct"].max(),
                "errors": hourly["errors"].sum(min_count=1),
                "discards": hourly["discards"].sum(min_count=1),
                "rx_power_dbm": hourly["rx_power_dbm"].mean(),
            }
        ).reset_index()
        table["time"] = table["ts"].map(_text)
        table = table.drop(columns="ts")
        table = table[["time", *[c for c in table.columns if c != "time"]]]
    table = table.round(2).astype(object).where(table.notna(), None)
    return {
        "device": device,
        "interface": port,
        "resolution": resolution,
        "rows": table.to_dict("records"),
    }


@server.tool(annotations=READ_ONLY)
def anomalies(start: str, end: str, device: str | None = None) -> list[dict]:
    """Anomalous stretches on each interface that overlap the time range.

    Each one comes from the learned hour-of-week baseline, the Isolation Forest, or both, and
    names the metrics that were unusual. Only the week of 2 to 8 November is scored. Pass a
    device to see only the stretches on that device's interfaces.
    """
    first, last = _window(start, end)
    runs = _runs()
    if device is not None:
        runs = runs[runs["device"] == _device(device)]
    runs = runs[(runs["start"] < last) & (runs["end"] > first)].sort_values(["start", "device"])
    return [
        {
            "device": r.device,
            "interface": r.interface,
            "start": _text(r.start),
            "end": _text(r.end),
            "unusual_metrics": r.metrics,
            "found_by": r.detector,
        }
        for r in runs.itertuples()
    ]


@server.tool(annotations=READ_ONLY)
def incidents() -> list[dict]:
    """Anomalies grouped into incidents by start time and by how the devices are connected.

    Each incident names the device that appears most often among its anomalous interfaces as
    the probable root cause. Built on demand from the clean data for 2 to 8 November.
    """
    table = _incidents()
    return [
        {
            "incident": r.incident,
            "start": _text(r.start),
            "end": _text(r.end),
            "summary": r.summary,
            "probable_root_cause": r.probable_root_cause,
            "anomalous_interfaces": r.interfaces,
            "devices": r.devices,
            "unusual_metrics": r.metrics,
        }
        for r in table.itertuples()
    ]


def _warm() -> None:
    """Build the database up front so the first tool call isn't the slow one."""
    data.ensure_samples()
    sqlite3.connect(f"file:{data.DB_PATH.as_posix()}?mode=ro", uri=True).close()


if __name__ == "__main__":
    _warm()
    server.run("stdio")
