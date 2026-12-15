"""What each device is in the fabric: its ASN, loopback address, and which port faces which peer."""

from dataclasses import dataclass, field
from ipaddress import ip_network

from ibn import fabric

SPINE_ASN = 65000
BORDER_ASN = 65200


@dataclass
class Port:
    name: str
    peer: str
    peer_port: str
    description: str


@dataclass
class DeviceFacts:
    name: str
    role: str
    vendor: str
    asn: int
    loopback: str
    ports: list[Port] = field(default_factory=list)
    segments: list[fabric.Segment] = field(default_factory=list)


def _number(name: str) -> int:
    return int("".join(ch for ch in name.rsplit("-", 1)[1] if ch.isdigit()))


def gateway(subnet: str) -> str:
    return str(next(ip_network(subnet).hosts()))


def inventory(site: str) -> dict[str, DeviceFacts]:
    site_no = fabric.SITES.index(site) + 1
    segments = fabric.segments(site)
    found: dict[str, DeviceFacts] = {}
    for dev in fabric.devices(site):
        n = _number(dev.name)
        octet, asn = {
            "spine": (0, SPINE_ASN),
            "leaf": (1, 65100 + n),
            "border": (2, BORDER_ASN),
        }[dev.role]
        found[dev.name] = DeviceFacts(
            dev.name,
            dev.role,
            dev.vendor,
            asn,
            f"10.25{site_no}.{octet}.{n}",
            segments=[s for s in segments if dev.name in s.leaves],
        )
    for link in fabric.links(site):
        for me, port, peer, peer_port in (
            (link.a, link.a_port, link.b, link.b_port),
            (link.b, link.b_port, link.a, link.a_port),
        ):
            word = "uplink to" if found[me].role != "spine" else "downlink to"
            found[me].ports.append(Port(port, peer, peer_port, f"{word} {peer}"))
    return found
