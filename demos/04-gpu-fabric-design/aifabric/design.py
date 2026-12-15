"""Work out what a rail-optimized, two-tier GPU fabric needs: switches, links and optics.

Run `uv run python -m aifabric.design clusters/train-512.yaml clusters/train-512-2to1.yaml`.
"""

import argparse
import math
import sys
from dataclasses import dataclass

from rich.console import Console
from rich.table import Table

from aifabric import cluster as cl


class NeedsThreeTiers(ValueError):
    """The design has more leaves than a spine has ports, so two tiers can't connect them."""


@dataclass(frozen=True)
class Design:
    name: str
    gpus: int
    servers: int
    rails: int
    oversubscription: float
    down_ports: int
    up_ports: int
    servers_per_leaf: int
    leaves_per_rail: int
    leaves: int
    uplinks: int
    spines: int
    gpu_links: int
    spine_links: int
    transceivers: int
    bisection_tbps: float
    bisection_per_gpu_gbps: float
    as_built_oversubscription: float

    def summary(self) -> dict:
        return {
            "name": self.name,
            "gpus": self.gpus,
            "servers": self.servers,
            "rails": self.rails,
            "leaf_ports_down_up": f"{self.down_ports}/{self.up_ports}",
            "leaves_per_rail": self.leaves_per_rail,
            "leaves": self.leaves,
            "spines": self.spines,
            "gpu_to_leaf_links": self.gpu_links,
            "leaf_to_spine_links": self.spine_links,
            "transceivers": self.transceivers,
            "oversubscription_as_built": round(self.as_built_oversubscription, 2),
            "bisection_tbps": round(self.bisection_tbps, 1),
            "bisection_per_gpu_gbps": round(self.bisection_per_gpu_gbps, 1),
        }


def split_ports(switch_ports: int, oversubscription: float) -> tuple[int, int]:
    """Split a leaf's ports into (down, up) so down is `oversubscription` times up.

    1:1 on 64 ports gives 32/32. 2:1 gives 42/21, which leaves one port unused but keeps the
    ratio exact, and that's how people usually cable it.
    """
    up = int(switch_ports // (1 + oversubscription))
    down = round(up * oversubscription)
    while down + up > switch_ports:
        down -= 1
    return down, up


def compute(c: cl.Cluster) -> Design:
    down, up = split_ports(c.switch_ports, c.oversubscription)
    if up < 1:
        raise cl.SpecError("That oversubscription leaves no uplinks on the leaf.")
    leaves_per_rail = math.ceil(c.servers / down)
    leaves = leaves_per_rail * c.gpus_per_server
    # A two-tier design needs every leaf to reach every spine, so each spine port is a leaf.
    if leaves > c.switch_ports:
        raise NeedsThreeTiers(
            f"{c.gpus} GPUs need {leaves} leaves, but a spine has only {c.switch_ports} ports. "
            "This design needs a third tier (a super-spine), which this calculator doesn't model."
        )
    uplinks = leaves * up
    spines = math.ceil(uplinks / c.switch_ports)
    gpu_links = c.gpus
    # Two optics per link: one at each end. This counts the NIC-side optics, and it assumes
    # every link is optical. Short copper or AOC cables would lower the real number.
    transceivers = 2 * (gpu_links + uplinks)
    # Bisection is capped by whichever is smaller: the uplinks or the GPU-facing capacity.
    cut_gbps = min(uplinks, gpu_links) * c.nic_gbps / 2
    servers_per_leaf = math.ceil(c.servers / leaves_per_rail)
    return Design(
        name=c.name,
        gpus=c.gpus,
        servers=c.servers,
        rails=c.gpus_per_server,
        oversubscription=c.oversubscription,
        down_ports=down,
        up_ports=up,
        servers_per_leaf=servers_per_leaf,
        leaves_per_rail=leaves_per_rail,
        leaves=leaves,
        uplinks=uplinks,
        spines=spines,
        gpu_links=gpu_links,
        spine_links=uplinks,
        transceivers=transceivers,
        bisection_tbps=cut_gbps / 1000,
        bisection_per_gpu_gbps=cut_gbps / (c.gpus / 2),
        as_built_oversubscription=servers_per_leaf / up,
    )


ROWS = [
    ("GPUs", lambda d: f"{d.gpus:,}"),
    ("Servers (8 GPUs each)", lambda d: f"{d.servers:,}"),
    ("Rails", lambda d: str(d.rails)),
    ("Oversubscription (planned)", lambda d: f"{d.oversubscription:g}:1"),
    ("Leaf ports down / up", lambda d: f"{d.down_ports} / {d.up_ports}"),
    ("Leaves per rail", lambda d: str(d.leaves_per_rail)),
    ("Leaf switches", lambda d: str(d.leaves)),
    ("Spine switches", lambda d: str(d.spines)),
    ("GPU-to-leaf links", lambda d: f"{d.gpu_links:,}"),
    ("Leaf-to-spine links", lambda d: f"{d.spine_links:,}"),
    ("Transceivers", lambda d: f"{d.transceivers:,}"),
    ("Oversubscription (as built)", lambda d: f"{d.as_built_oversubscription:.2f}:1"),
    ("Bisection bandwidth (Tbps)", lambda d: f"{d.bisection_tbps:,.1f}"),
    ("Bisection per GPU (Gbps)", lambda d: f"{d.bisection_per_gpu_gbps:,.1f}"),
]


def render(designs: list[Design]) -> Table:
    table = Table(title="Rail-optimized two-tier fabric", title_style="bold")
    table.add_column("")
    for d in designs:
        table.add_column(d.name, justify="right")
    for label, fmt in ROWS:
        table.add_row(label, *(fmt(d) for d in designs))
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Size a rail-optimized GPU fabric.")
    parser.add_argument("specs", nargs="+", help="one or more cluster YAML files")
    args = parser.parse_args(argv)
    console = Console(width=100)
    try:
        designs = [compute(cl.load(path)) for path in args.specs]
    except (cl.SpecError, NeedsThreeTiers) as error:
        console.print(f"[red]Error:[/red] {error}")
        return 1
    console.print(render(designs))
    console.print(
        "Transceivers count both ends of every link, including the NIC side, and assume\n"
        "all links are optical. 'As built' divides the servers on a leaf by its uplinks."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
