"""Model one ring all-reduce step at flow level, and show how routing and placement change it.

Run `uv run python -m aifabric.simulate clusters/train-512.yaml --routing ecmp --placement scattered`.

The model is deliberately small. Every GPU sends one long-lived flow to the same-numbered GPU on
the next server in its ring, and each flow wants the full NIC rate. A link shared by n flows
gives each of them 1/n of its capacity, and a flow runs at the rate of its most crowded link.
That's a simple approximation of what real congestion control settles on, not a packet simulator.
The step is over when the slowest flow finishes, so the step time is set by the worst link.
"""

import argparse
import sys
import zlib
from dataclasses import dataclass, field

import matplotlib
import numpy as np
from rich.console import Console
from rich.table import Table

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from aifabric import cluster as cl
from aifabric import design as dz

SEED = 0
ROCEV2_PORT = 4791
MESSAGE_GB = 1.0
OUTPUT = cl.PROJECT / "output"
ROUTINGS = ("ecmp", "spray")
PLACEMENTS = ("rail", "scattered")

# Link keys are ("up", leaf, uplink) for leaf-to-spine and ("down", leaf, uplink) for the same
# cable in the spine-to-leaf direction. Capacity is shared by name, load is kept per direction.
Link = tuple[str, int, int]


@dataclass
class Result:
    cluster: str
    routing: str
    placement: str
    flows: int
    cross_leaf_flows: int
    busiest_link: Link
    busiest_load: float
    slowest_rate: float
    ratio: float
    step_ms: float
    ideal_ms: float
    link_loads: list[float] = field(default_factory=list)

    def hottest(self) -> str:
        """Say where the busiest link is, in the same words the footer uses."""
        kind, leaf, uplink = self.busiest_link
        return f"leaf {leaf}, uplink {uplink} ({'to' if kind == 'up' else 'from'} the spine)"

    def summary(self) -> dict:
        kind, leaf, uplink = self.busiest_link
        return {
            "routing": self.routing,
            "placement": self.placement,
            "flows": self.flows,
            "cross_spine_flows": self.cross_leaf_flows,
            "busiest_link": f"leaf {leaf} uplink {uplink} ({'to' if kind == 'up' else 'from'} spine)",
            "busiest_link_flows": round(self.busiest_load, 2),
            "slowest_flow_gbps_share": round(self.slowest_rate, 3),
            "step_ms": round(self.step_ms, 2),
            "ideal_ms": round(self.ideal_ms, 2),
            "ratio_to_ideal": round(self.ratio, 2),
        }


def ring_order(servers: int, placement: str, rng: np.random.Generator) -> list[int]:
    """Order the servers around the ring. Server numbers follow the leaf groups they plug into."""
    order = list(range(servers))
    if placement == "scattered":
        # A busy shared cluster hands a job whatever servers are free, so neighbours in the
        # ring are rarely neighbours on a leaf.
        order = [int(i) for i in rng.permutation(servers)]
    return order


def ecmp_hash(src: str, dst: str, sport: int, salt: str) -> int:
    """Hash the 5-tuple the way a switch would, but with a stable function so runs repeat."""
    return zlib.crc32(f"{salt}|{src}|{dst}|{sport}|{ROCEV2_PORT}|udp".encode())


def ip(rail: int, server: int) -> str:
    return f"10.{rail}.{server // 256}.{server % 256}"


def simulate(
    c: cl.Cluster,
    routing: str = "ecmp",
    placement: str = "rail",
    seed: int = SEED,
    fail_link: tuple[int, int] | None = None,
    degrade_link: tuple[int, int] | None = None,
) -> Result:
    if routing not in ROUTINGS:
        raise cl.SpecError(f"routing must be one of {', '.join(ROUTINGS)}.")
    if placement not in PLACEMENTS:
        raise cl.SpecError(f"placement must be one of {', '.join(PLACEMENTS)}.")
    d = dz.compute(c)
    rng = np.random.default_rng(seed)
    order = ring_order(c.servers, placement, rng)

    per_leaf = d.servers_per_leaf

    def leaf_of(rail: int, server: int) -> int:
        return rail * d.leaves_per_rail + server // per_leaf

    def spine_of(leaf: int, uplink: int) -> int:
        # Uplinks are dealt out to spines in turn, so every spine ends up with the same count.
        return (leaf * d.up_ports + uplink) % d.spines

    dead = {fail_link} if fail_link else set()
    for link in (fail_link, degrade_link):
        if link and not (0 <= link[0] < d.leaves and 0 <= link[1] < d.up_ports):
            raise cl.SpecError(
                f"No such uplink {link[0]}:{link[1]}. Leaves run 0-{d.leaves - 1} and "
                f"uplinks 0-{d.up_ports - 1}."
            )
    alive = {
        leaf: [u for u in range(d.up_ports) if (leaf, u) not in dead] for leaf in range(d.leaves)
    }
    if fail_link and not alive[fail_link[0]]:
        raise cl.SpecError("That leaf has no uplinks left.")

    capacity: dict[tuple[int, int], float] = {}
    if degrade_link:
        capacity[degrade_link] = 0.5

    flows = []  # (src_leaf, dst_leaf, src_ip, dst_ip, sport)
    for rail in range(c.gpus_per_server):
        for i, src in enumerate(order):
            dst = order[(i + 1) % len(order)]
            sport = 49152 + int(rng.integers(0, 16384))
            flows.append(
                (leaf_of(rail, src), leaf_of(rail, dst), ip(rail, src), ip(rail, dst), sport)
            )

    load: dict[Link, float] = {}
    paths: list[list[tuple[Link, float]]] = []
    cross = 0
    for src_leaf, dst_leaf, src_ip, dst_ip, sport in flows:
        if src_leaf == dst_leaf:
            paths.append([])  # stays on the leaf, which is non-blocking
            continue
        cross += 1
        path: list[tuple[Link, float]] = []
        if routing == "ecmp":
            up = alive[src_leaf][ecmp_hash(src_ip, dst_ip, sport, "leaf") % len(alive[src_leaf])]
            spine = spine_of(src_leaf, up)
            # The spine picks among its surviving links to the destination leaf.
            back = [u for u in alive[dst_leaf] if spine_of(dst_leaf, u) == spine]
            if not back:
                back = alive[dst_leaf]
            down = back[ecmp_hash(src_ip, dst_ip, sport, "spine") % len(back)]
            path = [(("up", src_leaf, up), 1.0), (("down", dst_leaf, down), 1.0)]
        else:
            share_up = 1 / len(alive[src_leaf])
            share_down = 1 / len(alive[dst_leaf])
            path = [(("up", src_leaf, u), share_up) for u in alive[src_leaf]]
            path += [(("down", dst_leaf, u), share_down) for u in alive[dst_leaf]]
        for link, share in path:
            load[link] = load.get(link, 0.0) + share
        paths.append(path)

    def scale(link: Link) -> float:
        cap = capacity.get((link[1], link[2]), 1.0)
        return min(1.0, cap / load[link])

    # A flow's rate is set by its most crowded link. Spread-out flows are limited by their worst
    # share, because the job moves on only when every part of the flow has arrived.
    rates = [min((scale(link) for link, _ in path), default=1.0) for path in paths]
    slowest = min(rates)
    ideal_ms = MESSAGE_GB * 8 / c.nic_gbps * 1000
    busiest = max(load, key=lambda link: (load[link], link))
    # Count each cable in both directions, because the spine-to-leaf side can be the hotter one.
    link_loads = [
        load.get((direction, leaf, u), 0.0)
        for direction in ("up", "down")
        for leaf in range(d.leaves)
        for u in alive[leaf]
    ]
    return Result(
        cluster=c.name,
        routing=routing,
        placement=placement,
        flows=len(flows),
        cross_leaf_flows=cross,
        busiest_link=busiest,
        busiest_load=load[busiest],
        slowest_rate=slowest,
        ratio=1 / slowest,
        step_ms=ideal_ms / slowest,
        ideal_ms=ideal_ms,
        link_loads=link_loads,
    )


def _draw_hist(ax, r: Result, title_size: int = 15) -> None:
    loads = np.array(r.link_loads)
    # Spray loads are fractions of a flow, so they need finer groups than ECMP's whole flows.
    step = 1 if r.routing == "ecmp" else 0.01
    keys = np.round(loads / step) * step
    values, counts = np.unique(np.round(keys, 2), return_counts=True)
    colors = ["#2a6fbb" if v <= 1.0 else "#d9582b" for v in values]
    ax.bar([f"{v:.2f}" if step < 1 else f"{v:g}" for v in values], counts, color=colors)
    ax.set_title(f"{r.routing.upper()} + {r.placement}: {r.ratio:.2f}x ideal", fontsize=title_size)
    ax.set_xlabel("Flows on a link, counting each direction (orange = over capacity)", fontsize=12)
    ax.set_ylabel("Links (leaf-spine, per direction)", fontsize=12)
    ax.tick_params(labelsize=12)
    ax.spines[["top", "right"]].set_visible(False)


def save_chart(r: Result) -> str:
    OUTPUT.mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 5.5))
    _draw_hist(ax, r, 18)
    fig.tight_layout()
    path = OUTPUT / f"link-load-{r.cluster}-{r.routing}-{r.placement}.png"
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return f"output/{path.name}"


def save_compare_chart(results: list[Result]) -> str:
    OUTPUT.mkdir(exist_ok=True)
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.5))
    for ax, r in zip(axes.flat, results, strict=True):
        _draw_hist(ax, r)
    fig.suptitle(f"{results[0].cluster}: flows per link, routing and placement", fontsize=20)
    fig.tight_layout()
    path = OUTPUT / f"routing-and-placement-{results[0].cluster}.png"
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return f"output/{path.name}"


def _link_arg(text: str) -> tuple[int, int]:
    try:
        leaf, uplink = text.split(":")
        return int(leaf), int(uplink)
    except ValueError:
        raise argparse.ArgumentTypeError("use <leaf>:<uplink-number>, such as 3:5") from None


def _row(r: Result) -> list[str]:
    s = r.summary()
    return [
        f"{r.routing}/{r.placement}",
        str(r.cross_leaf_flows),
        f"{s['busiest_link_flows']:g}",
        f"{r.slowest_rate:.2f}",
        f"{r.step_ms:.1f} ms",
        f"{r.ratio:.2f}x",
    ]


def render(results: list[Result], title: str) -> Table:
    table = Table(title=title, title_style="bold")
    for name in ("Routing/placement", "Cross-spine flows", "Hottest link", "Slowest flow"):
        table.add_column(name, justify="right" if name != "Routing/placement" else "left")
    table.add_column("Step time", justify="right")
    table.add_column("vs ideal", justify="right")
    for r in results:
        table.add_row(*_row(r))
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Simulate one ring all-reduce step.")
    parser.add_argument("spec", help="cluster YAML file")
    parser.add_argument("--routing", choices=ROUTINGS, default="ecmp")
    parser.add_argument("--placement", choices=PLACEMENTS, default="rail")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--fail-link", type=_link_arg, help="remove an uplink, as <leaf>:<uplink>")
    parser.add_argument("--degrade-link", type=_link_arg, help="halve an uplink's speed")
    parser.add_argument("--compare", action="store_true", help="run all four combinations")
    args = parser.parse_args(argv)
    console = Console(width=100)
    try:
        c = cl.load(args.spec)
        if args.compare:
            results = [simulate(c, r, p, args.seed) for r in ROUTINGS for p in PLACEMENTS]
            console.print(render(results, f"{c.name}: one all-reduce step, four ways"))
            console.print("Hottest link in each run:")
            for r in results:
                console.print(f"  {r.routing}/{r.placement}: {r.hottest()}")
            console.print(f"Chart: {save_compare_chart(results)}")
            return 0
        result = simulate(
            c, args.routing, args.placement, args.seed, args.fail_link, args.degrade_link
        )
    except (cl.SpecError, dz.NeedsThreeTiers) as error:
        console.print(f"[red]Error:[/red] {error}")
        return 1
    note = ""
    if args.fail_link:
        note = f", link {args.fail_link[0]}:{args.fail_link[1]} down"
    if args.degrade_link:
        note += f", link {args.degrade_link[0]}:{args.degrade_link[1]} at half speed"
    title = f"{c.name}: {args.routing} + {args.placement}{note}"
    console.print(render([result], title))
    console.print(
        f"Flows: {result.flows}. Hottest link: {result.hottest()}. "
        f"Ideal step: {result.ideal_ms:.1f} ms."
    )
    console.print(f"Chart: {save_chart(result)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
