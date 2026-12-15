"""The sample data center fabric, the inventory every other module joins against.

Every site is built from the same design: two spines, six leaves in three pairs, and a border
leaf that connects the fabric to the outside world. Each leaf has one 100G uplink to each spine,
so it keeps forwarding when one uplink is down. Each leaf pair hosts 48 servers, and every server
has one 25G link to each leaf in its pair, so it keeps working when one of those links is down.

Leaves 5 and 6 come from a second vendor, which names its ports differently. Real fabrics are
rarely single-vendor, and the naming difference is the first thing any tool that reads more
than one vendor's data has to deal with.

Demos 1, 2, and 3 each keep an identical copy of this file, so the same device names, ports, and
segments show up in the telemetry, the optics readings, and the intent.
"""

from dataclasses import dataclass

import networkx as nx

SITES = ("dc1", "dc2", "dc3")

UPLINK_GBPS = 100
ACCESS_GBPS = 25
SERVERS_PER_PAIR = 48

# Leaf numbers in each pair, and the segments each pair hosts. The payments and dev segments
# share a pair on purpose: keeping them apart is a policy decision, not an accident of cabling.
LEAF_PAIRS = ((1, 2), (3, 4), (5, 6))
VENDOR_B_LEAVES = frozenset({5, 6})


@dataclass(frozen=True)
class Device:
    name: str
    site: str
    role: str  # "spine", "leaf", or "border"
    vendor: str  # "A" or "B"


@dataclass(frozen=True)
class Link:
    a: str
    a_port: str
    b: str
    b_port: str
    speed_gbps: int

    @property
    def name(self) -> str:
        return f"{self.a}:{self.a_port} <> {self.b}:{self.b_port}"


@dataclass(frozen=True)
class AccessPort:
    leaf: str
    port: str
    server: str
    segment: str
    speed_gbps: int


@dataclass(frozen=True)
class Segment:
    name: str
    vlan: int
    subnet: str
    leaves: tuple[str, str]


def _site_index(site: str) -> int:
    if site not in SITES:
        raise ValueError(f"Unknown site {site!r}. Sites: {', '.join(SITES)}.")
    return SITES.index(site) + 1


def _vendor(leaf_number: int) -> str:
    return "B" if leaf_number in VENDOR_B_LEAVES else "A"


def _access_port_name(leaf_number: int, index: int) -> str:
    """Name the index-th server-facing port, counting from zero."""
    if leaf_number in VENDOR_B_LEAVES:
        return f"et-0/0/{index}"
    return f"Ethernet1/{index + 1}"


def _uplink_port_name(leaf_number: int, spine_number: int) -> str:
    """Name a leaf's uplink to spine 1 or spine 2."""
    if leaf_number in VENDOR_B_LEAVES:
        return f"et-0/0/{47 + spine_number}"
    return f"Ethernet1/{48 + spine_number}"


def devices(site: str = "dc1") -> list[Device]:
    _site_index(site)
    found = [Device(f"{site}-spine{n}", site, "spine", "A") for n in (1, 2)]
    found += [Device(f"{site}-leaf{n}", site, "leaf", _vendor(n)) for n in range(1, 7)]
    found.append(Device(f"{site}-border1", site, "border", "A"))
    return found


def links(site: str = "dc1") -> list[Link]:
    """Every fabric link: each leaf and the border leaf to each spine."""
    _site_index(site)
    found = []
    for spine in (1, 2):
        for leaf in range(1, 7):
            found.append(
                Link(
                    f"{site}-leaf{leaf}",
                    _uplink_port_name(leaf, spine),
                    f"{site}-spine{spine}",
                    f"Ethernet1/{leaf}",
                    UPLINK_GBPS,
                )
            )
        found.append(
            Link(
                f"{site}-border1",
                f"Ethernet1/{48 + spine}",
                f"{site}-spine{spine}",
                "Ethernet1/7",
                UPLINK_GBPS,
            )
        )
    return found


def segments(site: str = "dc1") -> list[Segment]:
    i = _site_index(site)
    return [
        Segment("web", 110, f"10.{i}.10.0/24", (f"{site}-leaf1", f"{site}-leaf2")),
        Segment("app", 120, f"10.{i}.20.0/24", (f"{site}-leaf3", f"{site}-leaf4")),
        Segment("payments", 130, f"10.{i}.30.0/24", (f"{site}-leaf5", f"{site}-leaf6")),
        Segment("dev", 140, f"10.{i}.40.0/24", (f"{site}-leaf5", f"{site}-leaf6")),
    ]


def access_ports(site: str = "dc1") -> list[AccessPort]:
    """Every server-facing port. Each server appears twice, once on each leaf of its pair."""
    _site_index(site)
    found = []
    for first, second in LEAF_PAIRS:
        for index in range(SERVERS_PER_PAIR):
            if first == 1:
                segment, server = "web", f"{site}-web-{index + 1:02d}"
            elif first == 3:
                segment, server = "app", f"{site}-app-{index + 1:02d}"
            elif index < SERVERS_PER_PAIR // 2:
                segment, server = "payments", f"{site}-pay-{index + 1:02d}"
            else:
                segment, server = "dev", f"{site}-dev-{index - SERVERS_PER_PAIR // 2 + 1:02d}"
            for leaf in (first, second):
                found.append(
                    AccessPort(
                        f"{site}-leaf{leaf}",
                        _access_port_name(leaf, index),
                        server,
                        segment,
                        ACCESS_GBPS,
                    )
                )
    return found


def uplinks(leaf: str) -> list[Link]:
    """A leaf's links to the spines, or the border leaf's."""
    site = leaf.split("-", 1)[0]
    return [link for link in links(site) if link.a == leaf]


def interfaces(site: str = "dc1") -> list[dict]:
    """Both ends of every fabric link, one row per interface, as a collector would see them."""
    rows = []
    for link in links(site):
        for device, port, peer, peer_port in (
            (link.a, link.a_port, link.b, link.b_port),
            (link.b, link.b_port, link.a, link.a_port),
        ):
            rows.append(
                {
                    "device": device,
                    "interface": port,
                    "peer_device": peer,
                    "peer_interface": peer_port,
                    "speed_gbps": link.speed_gbps,
                }
            )
    return rows


def graph(site: str = "dc1", servers: bool = False) -> nx.Graph:
    """The fabric as a graph, with a device on every node and a link on every edge.

    With servers=True, each server is a node too, connected to both leaves in its pair.
    """
    g = nx.Graph()
    for device in devices(site):
        g.add_node(device.name, role=device.role, vendor=device.vendor, site=site)
    for link in links(site):
        g.add_edge(
            link.a,
            link.b,
            ports={link.a: link.a_port, link.b: link.b_port},
            speed_gbps=link.speed_gbps,
        )
    if servers:
        for port in access_ports(site):
            g.add_node(port.server, role="server", segment=port.segment, site=site)
            g.add_edge(
                port.leaf,
                port.server,
                ports={port.leaf: port.port},
                speed_gbps=port.speed_gbps,
            )
    return g
