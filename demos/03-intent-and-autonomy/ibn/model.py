"""Read device configs back into a model: interfaces, BGP, VLANs, and each segment's ACL.

This is the small digital twin. It never talks to a device. It reads text, so the same code
checks configs that haven't been deployed yet and configs pulled from the running network.
"""

import shlex
from dataclasses import dataclass, field
from ipaddress import ip_network

import networkx as nx

from ibn import fabric
from ibn.inventory import inventory


@dataclass(frozen=True)
class AclLine:
    seq: int
    action: str  # "permit" or "deny"
    proto: str  # "ip", "tcp", or "udp"
    src: str  # a CIDR or "any"
    dst: str
    port: int | None = None

    @property
    def text(self) -> str:
        port = f" eq {self.port}" if self.port else ""
        return f"{self.seq} {self.action} {self.proto} {self.src} {self.dst}{port}"

    def matches(self, src: str, dst: str, proto: str, port: int) -> bool:
        return (
            _covers(self.src, src)
            and _covers(self.dst, dst)
            and self.proto in ("ip", proto)
            and self.port in (None, port)
        )


def _covers(spec: str, cidr: str) -> bool:
    return spec == "any" or ip_network(cidr).subnet_of(ip_network(spec))


def evaluate(lines: list[AclLine], src: str, dst: str, proto: str, port: int):
    """First match wins. Returns (permitted, the line that decided it or None for implicit deny)."""
    for line in lines:
        if line.matches(src, dst, proto, port):
            return line.action == "permit", line
    return False, None


def permits_anything(lines: list[AclLine], src: str, dst: str):
    """True with the offending line if any traffic from src to dst could get through."""
    for line in lines:
        if not (_covers(line.src, src) and _covers(line.dst, dst)):
            continue
        if line.action == "permit":
            return True, line
        if line.proto == "ip" and line.port is None:
            return False, line
    return False, None


@dataclass
class DeviceModel:
    name: str
    interfaces: dict[str, bool] = field(default_factory=dict)  # port -> admin up
    bgp_neighbors: set[str] = field(default_factory=set)
    vlans: dict[int, str] = field(default_factory=dict)
    svi_acl: dict[int, str] = field(default_factory=dict)
    acls: dict[str, list[AclLine]] = field(default_factory=dict)


def parse_vendor_a(name: str, text: str) -> DeviceModel:
    dev = DeviceModel(name)
    block: tuple[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("!"):
            block = None
            continue
        tok = line.split()
        if not raw.startswith(" "):
            block = (tok[0], tok[1] if len(tok) > 1 else "")
            if tok[0] == "interface" and not tok[1].startswith("Vlan"):
                dev.interfaces.setdefault(tok[1], True)
            elif tok[0] == "ip" and tok[1] == "access-list":
                block = ("acl", tok[2])
                dev.acls[tok[2]] = []
            elif tok[0] == "vlan":
                dev.vlans[int(tok[1])] = ""
            continue
        kind, key = block or ("", "")
        if kind == "interface" and line == "shutdown" and key in dev.interfaces:
            dev.interfaces[key] = False
        elif kind == "interface" and key.startswith("Vlan") and tok[:2] == ["ip", "access-group"]:
            dev.svi_acl[int(key[4:])] = tok[2]
        elif kind == "vlan" and tok[0] == "name":
            dev.vlans[int(key)] = tok[1]
        elif kind == "acl":
            port = int(tok[6]) if len(tok) > 6 and tok[5] == "eq" else None
            dev.acls[key].append(AclLine(int(tok[0]), tok[1], tok[2], tok[3], tok[4], port))
        elif kind == "router" and tok[0] == "neighbor" and tok[2] == "remote-as":
            dev.bgp_neighbors.add(tok[1])
    return dev


def parse_vendor_b(name: str, text: str) -> DeviceModel:
    dev = DeviceModel(name)
    terms: dict[str, dict[int, dict[str, str]]] = {}
    for raw in text.splitlines():
        if not raw.startswith("set "):
            continue
        t = shlex.split(raw)[1:]
        if t[0] == "vlans" and t[2] == "vlan-id":
            dev.vlans[int(t[3])] = t[1]
        elif t[0] == "interfaces" and t[1] == "irb" and "filter" in t:
            dev.svi_acl[int(t[3])] = t[-1]
        elif t[0] == "interfaces" and t[1] != "irb":
            if t[2] == "disable":
                dev.interfaces[t[1]] = False
            else:
                dev.interfaces.setdefault(t[1], True)
        elif t[0] == "firewall":
            # set firewall family inet filter NAME term N (from KEY VALUE | then ACTION)
            acl, term, rest = t[4], int(t[6]), t[7:]
            entry = terms.setdefault(acl, {}).setdefault(term, {})
            if rest[0] == "from":
                entry[rest[1]] = rest[2]
            else:
                entry["then"] = rest[1]
        elif t[0] == "protocols" and t[-2] == "peer-as":
            dev.bgp_neighbors.add(t[5])
    for acl, numbered in terms.items():
        dev.acls[acl] = [
            AclLine(
                seq,
                "permit" if e.get("then") == "accept" else "deny",
                e.get("protocol", "ip"),
                e.get("source-address", "any"),
                e.get("destination-address", "any"),
                int(e["destination-port"]) if "destination-port" in e else None,
            )
            for seq, e in sorted(numbered.items())
        ]
    return dev


class Network:
    """Every device's model plus the forwarding graph built from them."""

    def __init__(self, site: str, configs: dict[str, str]):
        self.site = site
        self.facts = inventory(site)
        self.devices: dict[str, DeviceModel] = {}
        for name, text in configs.items():
            parser = parse_vendor_a if self.facts[name].vendor == "A" else parse_vendor_b
            self.devices[name] = parser(name, text)

    def link_problem(self, link: fabric.Link) -> str | None:
        """Why a fabric link can't carry traffic, or None when it can."""
        for dev, port, peer in ((link.a, link.a_port, link.b), (link.b, link.b_port, link.a)):
            model = self.devices.get(dev)
            if model is None:
                return f"{dev} has no config"
            if port not in model.interfaces:
                return f"{port} isn't configured on {dev}"
            if not model.interfaces[port]:
                return f"{port} on {dev} is shut down"
            if self.facts[peer].loopback not in model.bgp_neighbors:
                return f"{dev} has no BGP session to {peer}"
        return None

    def graph(self) -> nx.Graph:
        """Devices as nodes and only the links that are up on both ends as edges."""
        g = nx.Graph()
        g.add_nodes_from(self.devices)
        for link in fabric.links(self.site):
            if self.link_problem(link) is None:
                g.add_edge(link.a, link.b)
        return g
