"""Load and validate a cluster spec."""

from dataclasses import dataclass
from pathlib import Path

import yaml

PROJECT = Path(__file__).resolve().parent.parent
CLUSTERS = PROJECT / "clusters"


class SpecError(ValueError):
    """The cluster spec is missing something or has a value that can't work."""


@dataclass(frozen=True)
class Cluster:
    name: str
    servers: int
    gpus_per_server: int
    nic_gbps: int
    switch_ports: int
    oversubscription: float

    @property
    def gpus(self) -> int:
        return self.servers * self.gpus_per_server

    def __post_init__(self) -> None:
        for field in ("servers", "gpus_per_server", "nic_gbps", "switch_ports"):
            value = getattr(self, field)
            if not isinstance(value, int) or value < 1:
                raise SpecError(f"{field} must be a whole number of at least 1, got {value!r}.")
        if self.servers < 2:
            raise SpecError("A collective needs at least 2 servers.")
        if self.switch_ports < 4:
            raise SpecError("switch_ports must be at least 4.")
        if not 1 <= self.oversubscription <= 8:
            raise SpecError(
                f"oversubscription must be between 1 and 8, got {self.oversubscription}."
            )


def from_numbers(
    gpus: int,
    gpus_per_server: int = 8,
    nic_gbps: int = 400,
    switch_ports: int = 64,
    oversubscription: float = 1.0,
    name: str | None = None,
) -> Cluster:
    """Build a cluster from the numbers a person would say out loud."""
    if gpus_per_server < 1 or gpus < 1 or gpus % gpus_per_server:
        raise SpecError(f"gpus ({gpus}) must be a multiple of gpus_per_server ({gpus_per_server}).")
    return Cluster(
        name=name or f"{gpus}-gpu",
        servers=gpus // gpus_per_server,
        gpus_per_server=gpus_per_server,
        nic_gbps=nic_gbps,
        switch_ports=switch_ports,
        oversubscription=float(oversubscription),
    )


def load(path: str | Path) -> Cluster:
    path = Path(path)
    if not path.is_file():
        raise SpecError(f"No cluster spec at {path}.")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    missing = [
        key
        for key in ("servers", "gpus_per_server", "nic_gbps", "switch_ports", "oversubscription")
        if key not in data
    ]
    if missing:
        raise SpecError(f"{path.name} is missing: {', '.join(missing)}.")
    return Cluster(
        name=str(data.get("name", path.stem)),
        servers=data["servers"],
        gpus_per_server=data["gpus_per_server"],
        nic_gbps=data["nic_gbps"],
        switch_ports=data["switch_ports"],
        oversubscription=float(data["oversubscription"]),
    )
