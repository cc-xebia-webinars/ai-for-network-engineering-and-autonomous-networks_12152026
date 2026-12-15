"""aifabric: a read-only MCP server that puts the team's fabric calculator and simulator in reach.

An agent asked to size a GPU fabric tends to do the arithmetic itself and get it
subtly wrong. These tools run the same design and simulation code as the command line, so every
number an agent reports can come from a tool result. Nothing here writes a file.

Claude Code starts it from `.mcp.json` with `uv run python -m aifabric.server`.
"""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from aifabric import cluster as cl
from aifabric import design as dz
from aifabric import simulate as sim

# Every tool only computes, so clients can call them without asking for approval each time.
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)

server = MCPServer(
    name="aifabric",
    instructions=(
        "A calculator and a flow-level simulator for rail-optimized, two-tier GPU training "
        "fabrics. Use them instead of working out port counts or step times by hand, and report "
        "the numbers they return."
    ),
)


def _cluster(
    gpus: int, gpus_per_server: int, nic_gbps: int, switch_ports: int, oversubscription: float
) -> cl.Cluster:
    try:
        return cl.from_numbers(gpus, gpus_per_server, nic_gbps, switch_ports, oversubscription)
    except cl.SpecError as error:
        # ToolError is the one exception whose message reaches the agent.
        raise ToolError(str(error)) from error


def _design(c: cl.Cluster) -> dz.Design:
    try:
        return dz.compute(c)
    except (cl.SpecError, dz.NeedsThreeTiers) as error:
        raise ToolError(str(error)) from error


@server.tool(annotations=READ_ONLY)
def design_fabric(
    gpus: int,
    gpus_per_server: int = 8,
    nic_gbps: int = 400,
    switch_ports: int = 64,
    oversubscription: float = 1.0,
) -> dict:
    """Size a rail-optimized two-tier fabric: leaves, spines, links, transceivers, bisection.

    Oversubscription is the ratio of leaf downlinks to uplinks, so 1 means 1:1 and 2 means 2:1.
    Transceivers count both ends of every link and assume every link is optical. Fails with a
    clear message when the design needs a third tier.
    """
    return _design(
        _cluster(gpus, gpus_per_server, nic_gbps, switch_ports, oversubscription)
    ).summary()


@server.tool(annotations=READ_ONLY)
def simulate_allreduce(
    gpus: int,
    gpus_per_server: int = 8,
    nic_gbps: int = 400,
    switch_ports: int = 64,
    oversubscription: float = 1.0,
    routing: str = "ecmp",
    placement: str = "rail",
) -> dict:
    """Simulate one ring all-reduce step across the whole cluster and compare it with ideal.

    routing is "ecmp" (each flow hashed onto one uplink) or "spray" (each flow spread over all
    uplinks). placement is "rail" (ring neighbours mostly share a leaf) or "scattered" (the job's
    servers are spread around, as on a busy shared cluster). ratio_to_ideal is the step time
    divided by the time if every flow ran at full NIC speed. Also returns the design's
    transceiver and switch counts.
    """
    c = _cluster(gpus, gpus_per_server, nic_gbps, switch_ports, oversubscription)
    design = _design(c)
    try:
        result = sim.simulate(c, routing, placement)
    except cl.SpecError as error:
        raise ToolError(str(error)) from error
    summary = result.summary()
    summary["gpus"] = gpus
    summary["oversubscription"] = oversubscription
    summary["transceivers"] = design.transceivers
    summary["leaves"] = design.leaves
    summary["spines"] = design.spines
    return summary


@server.tool(annotations=READ_ONLY)
def list_cluster_specs() -> list[dict]:
    """List the cluster specs in the clusters folder with their main numbers."""
    specs = []
    for path in sorted(cl.CLUSTERS.glob("*.yaml")):
        try:
            c = cl.load(path)
        except cl.SpecError:
            continue
        specs.append(
            {
                "file": f"clusters/{path.name}",
                "gpus": c.gpus,
                "gpus_per_server": c.gpus_per_server,
                "nic_gbps": c.nic_gbps,
                "switch_ports": c.switch_ports,
                "oversubscription": c.oversubscription,
            }
        )
    return specs


if __name__ == "__main__":
    server.run("stdio")
