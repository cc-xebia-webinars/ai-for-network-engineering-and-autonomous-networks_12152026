"""Check every intent against the model and report PASS or FAIL with the evidence."""

import argparse
import sys
from dataclasses import dataclass, field

import networkx as nx

from ibn import compile as compiler
from ibn import fabric, paths, store
from ibn.intent import Intent, IntentError, load_intent
from ibn.model import Network, evaluate, permits_anything
from ibn.ui import console, results_table, short


@dataclass
class Result:
    intent: str
    kind: str
    passed: bool
    evidence: str
    devices: list[str] = field(default_factory=list)  # where the problem is, when it fails


def _acl(net: Network, leaf: str, segment: fabric.Segment):
    model = net.devices.get(leaf)
    name = model.svi_acl.get(segment.vlan) if model else None
    return name, (model.acls.get(name, []) if model and name else None)


def check_reachability(r, net: Network, g, segs) -> Result:
    src, dst = segs[r.from_segment], segs[r.to_segment]
    first_evidence = ""
    for leaf in src.leaves:
        paths_found = [nx_path(g, leaf, d) for d in dst.leaves]
        paths_found = [p for p in paths_found if p]
        if not paths_found:
            reason = f"no path from {short(leaf)} to {' or '.join(short(d) for d in dst.leaves)}"
            return Result(r.name, "reachability", False, reason, [leaf])
        path = min(paths_found, key=len)
        name, lines = _acl(net, leaf, src)
        if lines is None:
            continue
        permitted, line = evaluate(lines, src.subnet, dst.subnet, r.proto, r.port)
        if not permitted:
            why = f"{name} line {line.text}" if line else f"{name} has no matching line"
            return Result(
                r.name, "reachability", False, f"{short(leaf)} blocks {r.service}: {why}", [leaf]
            )
        first_evidence = first_evidence or (
            f"{' > '.join(short(p) for p in path)}; {name} line {line.text}"
        )
    return Result(r.name, "reachability", True, first_evidence or "path exists, no filter")


def nx_path(g, a: str, b: str):
    try:
        return nx.shortest_path(g, a, b)
    except nx.NetworkXNoPath, nx.NodeNotFound:
        return None


def check_isolation(iso, net: Network, segs) -> Result:
    src, dst = segs[iso.from_segment], segs[iso.to_segment]
    first_evidence = ""
    for leaf in src.leaves:
        name, lines = _acl(net, leaf, src)
        if lines is None:
            return Result(
                iso.name, "isolation", False, f"{short(leaf)} has no filter on {src.name}", [leaf]
            )
        leaks, line = permits_anything(lines, src.subnet, dst.subnet)
        if leaks:
            msg = f"{short(leaf)} {name} line {line.text} lets {src.name} reach {dst.name}"
            return Result(iso.name, "isolation", False, msg, [leaf])
        first_evidence = first_evidence or (
            f"{name} line {line.text}" if line else f"{name}: implicit deny"
        )
    return Result(iso.name, "isolation", True, f"nothing permitted; {first_evidence}")


def check_resilience(minimum: int, net: Network, g) -> Result:
    bad, notes = [], []
    leaves = [d for d in net.facts.values() if d.role == "leaf"]
    for leaf in leaves:
        up = g.degree(leaf.name)
        if up < minimum:
            bad.append(leaf.name)
            down = [
                net.link_problem(link)
                for link in fabric.links(net.site)
                if leaf.name in (link.a, link.b) and net.link_problem(link)
            ]
            notes.append(f"{short(leaf.name)} has {up} of {minimum} uplinks up ({'; '.join(down)})")
    name = "min_uplinks_per_leaf"
    if bad:
        return Result(name, "resilience", False, "; ".join(notes), bad)
    return Result(name, "resilience", True, f"all {len(leaves)} leaves have {minimum} uplinks up")


def check_capacity(limit: int, net: Network, util: dict) -> Result:
    name = "max_uplink_utilization_pct"
    over = sorted((pct, d, p) for (d, p), pct in util.items() if pct > limit)
    if over:
        pct, dev, port = over[-1]
        return Result(name, "capacity", False, f"{short(dev)} {port} at {pct}%", [dev])
    pct, dev, port = max((pct, d, p) for (d, p), pct in util.items())
    return Result(
        name, "capacity", True, f"highest uplink is {short(dev)} {port} at {pct}% (limit {limit}%)"
    )


def verify_all(intent: Intent, net: Network, util: dict) -> list[Result]:
    g = net.graph()
    segs = {s.name: s for s in fabric.segments(intent.site)}
    results = [check_reachability(r, net, g, segs) for r in intent.reachability]
    results += [check_isolation(i, net, segs) for i in intent.isolation]
    if intent.resilience:
        results.append(check_resilience(intent.resilience.min_uplinks_per_leaf, net, g))
    if intent.capacity:
        results.append(check_capacity(intent.capacity.max_uplink_utilization_pct, net, util))
    return results


def verify_configs(intent: Intent, configs: dict[str, str]) -> list[Result]:
    """Verify configs that haven't been deployed, using the baseline utilization."""
    return verify_all(
        intent, Network(intent.site, configs), store.baseline_utilization(intent.site)
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Verify the intent before anything is deployed.")
    parser.add_argument(
        "--in-memory",
        action="store_true",
        help="compile the intent file in memory instead of reading build/configs",
    )
    args = parser.parse_args(argv)
    try:
        intent = load_intent()
        intended = compiler.render_all(intent)
        configs = intended if args.in_memory else compiler.read_configs(paths.BUILD_DIR)
    except IntentError as exc:
        console.print("[red]Can't verify yet.[/red]")
        for problem in exc.problems:
            console.print(f"  - {problem}")
        return 1
    source = "compiled in memory from the intent file" if args.in_memory else "compiled configs"
    if configs != intended:
        console.print("[yellow]The compiled configs are older than the intent file.[/yellow]")
        console.print("Run 'uv run python -m ibn.compile' to refresh them.")
    results = verify_configs(intent, configs)
    console.print(results_table(results, f"Verification of the {source}, before deploy"))
    failed = [r for r in results if not r.passed]
    if failed:
        console.print(f"[bold red]{len(failed)} intent(s) would not hold. Don't deploy.[/bold red]")
        return 1
    console.print(f"[bold green]All {len(results)} intents hold.[/bold green] Safe to deploy.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
