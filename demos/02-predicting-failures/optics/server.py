"""Optics: a read-only MCP server that gives an agent the risk ranking, history, and policy.

The server never writes to the database. The ranking comes from the `risk_ranking` table that
`optics.explain` writes, so what an agent reads is exactly what the engineer saw. Nothing here
prints to stdout, which belongs to the protocol.

Claude Code starts it from `.mcp.json` with `uv run python -m optics.server`.
"""

import sqlite3
from functools import cache

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from optics import fabric
from optics.common import POLICY_PATH, connect

# Every tool only reads, so clients can call them without asking for approval each time.
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)

server = MCPServer(
    name="optics",
    instructions=(
        "Read-only tools for planning optic replacements: the weekly risk ranking with reasons, "
        "an optic's recent readings, what a set of swaps would take down, and the maintenance "
        "policy. Use them instead of working these out yourself. Times are UTC."
    ),
)

PAYMENTS_LEAVES = ("leaf5", "leaf6")


@cache
def _topology() -> dict:
    """Map each optic id to the link or access port it sits on, from the fabric inventory."""
    by_optic: dict[str, dict] = {}
    for site in fabric.SITES:
        for link in fabric.links(site):
            name = link.name
            for device, port, peer in (
                (link.a, link.a_port, link.b),
                (link.b, link.b_port, link.a),
            ):
                by_optic[f"{device}:{port}"] = {
                    "kind": "fabric",
                    "link": name,
                    "a": link.a,
                    "b": link.b,
                    "site": site,
                }
        for port in fabric.access_ports(site):
            by_optic[f"{port.leaf}:{port.port}"] = {
                "kind": "access",
                "leaf": port.leaf,
                "server": port.server,
                "site": site,
                "link": f"{port.leaf}:{port.port} <> {port.server}",
            }
    return by_optic


def _is_payments(device: str) -> bool:
    return device.split("-", 1)[1] in PAYMENTS_LEAVES


def _lookup(optic_id: str) -> dict:
    info = _topology().get(optic_id)
    if info is None:
        raise ToolError(f"Unknown optic {optic_id!r}. Ids look like dc1-leaf1:Ethernet1/1.")
    return info


def _leaf_end(info: dict) -> str:
    """The leaf or border device of a fabric link, whichever end the optic is on."""
    return next(d for d in (info["a"], info["b"]) if "spine" not in d)


def _spine_end(info: dict) -> str:
    return next(d for d in (info["a"], info["b"]) if "spine" in d)


def _effect(optic_id: str, info: dict) -> tuple[str, str]:
    """Return a short role name and a sentence about what goes down."""
    if info["kind"] == "access":
        return (
            "access",
            (
                f"Server {info['server']} loses one of its two 25G links (via {info['leaf']}). "
                "It stays up on its other link."
            ),
        )
    leaf, spine = _leaf_end(info), _spine_end(info)
    if "border" in leaf:
        return (
            "border-spine",
            f"{leaf} loses its 100G link to {spine} and keeps one of two uplinks (50% capacity).",
        )
    return (
        "leaf-spine",
        f"{leaf} loses its 100G uplink to {spine} and keeps one of two uplinks (50% capacity).",
    )


def _conflicts(optic_ids: list[str]) -> list[dict]:
    """Find sets of optics that together break redundancy."""
    infos = {oid: _lookup(oid) for oid in optic_ids}
    found = []

    # Group the fabric optics by link, since both ends of a link are the same outage.
    links: dict[str, list[str]] = {}
    for oid, info in infos.items():
        if info["kind"] == "fabric":
            links.setdefault(info["link"], []).append(oid)

    uplinks_by_leaf: dict[str, list[str]] = {}
    for name, ids in links.items():
        uplinks_by_leaf.setdefault(_leaf_end(infos[ids[0]]), []).append(name)
    for leaf, names in sorted(uplinks_by_leaf.items()):
        if len(names) >= 2:
            found.append(
                {
                    "type": "both_uplinks_of_leaf",
                    "optics": sorted(i for n in names for i in links[n]),
                    "detail": f"{leaf} would lose all of its uplinks at once.",
                }
            )

    ports_by_server: dict[str, list[str]] = {}
    for oid, info in infos.items():
        if info["kind"] == "access":
            ports_by_server.setdefault(info["server"], []).append(oid)
    for name, ids in sorted(ports_by_server.items()):
        if len(ids) >= 2:
            found.append(
                {
                    "type": "both_links_of_server",
                    "optics": sorted(ids),
                    "detail": f"Server {name} would lose both of its links.",
                }
            )

    # The same spine's link on both leaves of a pair leaves that pair with one spine each.
    pair_links: dict[tuple[str, str], list[str]] = {}
    for name, ids in links.items():
        leaf, spine = _leaf_end(infos[ids[0]]), _spine_end(infos[ids[0]])
        if "border" in leaf:
            continue
        site, leaf_name = leaf.split("-", 1)
        number = int(leaf_name.removeprefix("leaf"))
        pair = next(p for p in fabric.LEAF_PAIRS if number in p)
        pair_links.setdefault((f"{site}-leaf{pair[0]} and {site}-leaf{pair[1]}", spine), []).append(
            name
        )
    for (pair, spine), names in sorted(pair_links.items()):
        if len(names) >= 2:
            found.append(
                {
                    "type": "same_spine_on_both_leaves_of_pair",
                    "optics": sorted(i for n in names for i in links[n]),
                    "detail": (
                        f"{pair} would both lose their link to {spine}, "
                        "leaving each with a single spine."
                    ),
                }
            )
    return found


@server.tool(annotations=READ_ONLY)
def risk_ranking(top: int = 10) -> dict:
    """Return the optics most likely to fail soon, highest risk first, with plain-English reasons.

    The ranking is made on Sunday 1 November 2026 for the week starting Monday 2 November. Each
    optic has a risk score between 0 and 1, its model and lot, where it is, its link type, and
    up to three reasons that can be checked against optic_history.
    """
    if not 1 <= top <= 20:
        raise ToolError("top must be between 1 and 20.")
    conn = connect()
    try:
        try:
            rows = conn.execute(
                "SELECT * FROM risk_ranking ORDER BY rank LIMIT ?", (top,)
            ).fetchall()
        except sqlite3.OperationalError:
            raise ToolError(
                "There is no risk ranking yet. Run `uv run python -m optics.explain` first."
            ) from None
    finally:
        conn.close()
    return {
        "as_of": rows[0]["as_of"] if rows else None,
        "optics": [
            {
                "rank": r["rank"],
                "optic_id": r["optic_id"],
                "risk_score": r["risk_score"],
                "model": r["model"],
                "lot": r["lot"],
                "site": r["site"],
                "device": r["device"],
                "port": r["port"],
                "link_type": r["link_type"],
                "reasons": r["reasons"].split("; "),
            }
            for r in rows
        ],
    }


@server.tool(annotations=READ_ONLY)
def optic_history(optic_id: str, days: int = 30) -> dict:
    """Return an optic's most recent daily readings, oldest first, in compact rows.

    Columns are date, rx_power_dbm, tx_power_dbm, tx_bias_ma, temperature_c, fec_corrected and
    fec_uncorrected. The optic's model, lot, and install date come with it. An optic that has
    failed and been replaced has readings only up to the day before the failure.
    """
    if not 1 <= days <= 90:
        raise ToolError("days must be between 1 and 90.")
    conn = connect()
    try:
        optic = conn.execute("SELECT * FROM optics WHERE optic_id = ?", (optic_id,)).fetchone()
        if optic is None:
            raise ToolError(f"Unknown optic {optic_id!r}. Ids look like dc1-leaf1:Ethernet1/1.")
        rows = conn.execute(
            "SELECT date, rx_power_dbm, tx_power_dbm, tx_bias_ma, temperature_c, fec_corrected,"
            " fec_uncorrected FROM readings WHERE optic_id = ? ORDER BY date DESC LIMIT ?",
            (optic_id, days),
        ).fetchall()
    finally:
        conn.close()
    return {
        "optic_id": optic_id,
        "model": optic["model"],
        "lot": optic["lot"],
        "installed": optic["install_date"],
        "columns": [
            "date",
            "rx_power_dbm",
            "tx_power_dbm",
            "tx_bias_ma",
            "temperature_c",
            "fec_corrected",
            "fec_uncorrected",
        ],
        "rows": [list(r) for r in reversed(rows)],
    }


@server.tool(annotations=READ_ONLY)
def drain_impact(optic_ids: list[str]) -> dict:
    """Say what goes down when each optic is swapped, and whether the set breaks redundancy.

    Uses the fabric topology. Each optic gets its link, what is affected, and whether it sits on
    a payments leaf. The set is checked as a whole: conflicts lists groups of optics that must
    not be swapped in the same window because together they remove all redundancy.
    """
    if not optic_ids:
        raise ToolError("Give at least one optic id.")
    optics = []
    for oid in optic_ids:
        info = _lookup(oid)
        role, effect = _effect(oid, info)
        device = oid.split(":", 1)[0]
        leaf = info["leaf"] if info["kind"] == "access" else _leaf_end(info)
        optics.append(
            {
                "optic_id": oid,
                "role": role,
                "link": info["link"],
                "effect": effect,
                "payments_leaf": _is_payments(leaf) if "leaf" in leaf else False,
                "device": device,
            }
        )
    conflicts = _conflicts(list(dict.fromkeys(optic_ids)))
    return {
        "optics": optics,
        "breaks_redundancy": bool(conflicts),
        "conflicts": conflicts,
    }


@server.tool(annotations=READ_ONLY)
def maintenance_policy() -> str:
    """Return the text of the maintenance policy: windows, limits, and rules for swaps."""
    if not POLICY_PATH.is_file():
        raise ToolError("The maintenance policy file docs/maintenance-policy.md is missing.")
    return POLICY_PATH.read_text(encoding="utf-8")


if __name__ == "__main__":
    server.run("stdio")
