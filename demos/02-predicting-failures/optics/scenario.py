"""The failure model: which optics degrade, how, and when.

Failures are far more frequent than in a real fabric, about 8% of optics in 180 days, so the
model has enough examples to learn from. A failed optic is replaced and its readings simply
stop, which keeps the data easy to reason about.
"""

import zlib
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from optics import fabric
from optics.common import DAYS, START

SEED = 20261102


@dataclass(frozen=True)
class ModelSpec:
    name: str
    speed_gbps: int
    rx_dbm: float
    tx_dbm: float
    bias_ma: float
    temp_c: float
    rx_low_warn_dbm: float
    fec_median: float  # typical corrected FEC codewords per day
    lots: tuple[tuple[str, float], ...]  # lot code and its share of the model


MODELS = {
    spec.name: spec
    for spec in (
        ModelSpec(
            "25G-SR-a", 25, -2.5, -2.0, 6.5, 38.0, -9.5, 600, (("L24-03", 0.5), ("L25-06", 0.5))
        ),
        ModelSpec(
            "25G-SR-b",
            25,
            -2.8,
            -2.3,
            7.0,
            40.0,
            -9.5,
            600,
            (("L24-03", 0.4), ("L24-11", 0.3), ("L25-06", 0.3)),
        ),
        ModelSpec(
            "100G-SR4-a", 100, -1.5, -1.0, 7.5, 36.0, -8.5, 2500, (("L24-05", 0.5), ("L25-02", 0.5))
        ),
        ModelSpec("100G-LR4-a", 100, -3.0, 1.5, 60.0, 44.0, -9.0, 2500, (("L24-09", 1.0),)),
    )
}

# One lot of one 25G model is the "bad batch" that engineers would eventually spot.
BAD_MODEL, BAD_LOT = "25G-SR-b", "L24-11"
BASE_FAIL_RATE = 0.045
BAD_LOT_FAIL_RATE = 0.25
SUDDEN_SHARE = 0.12
BAIT_COUNT = 24

# Failures that haven't happened yet at the end of the data, but are underway. They make this
# week's ranking interesting: two conflicts and some optics on the payments leaves.
# (optic, signature, failure day, days of degradation). Day 180 is Monday 2 November.
PLANTED = {
    # Both uplinks of dc2-leaf4, one seen from the leaf and one from the spine.
    "dc2-leaf4:Ethernet1/49": ("connector", 183, 20),
    "dc2-spine2:Ethernet1/4": ("fec_growth", 184, 18),
    # Both links of one dual-homed server.
    "dc1-leaf3:Ethernet1/12": ("laser_aging", 185, 24),
    "dc1-leaf4:Ethernet1/12": ("connector", 184, 18),
    # Two optics on payments leaves.
    "dc3-leaf5:et-0/0/7": ("fec_growth", 186, 16),
    "dc1-leaf6:et-0/0/48": ("connector", 183, 22),
    # Four that are safe to swap together.
    "dc1-border1:Ethernet1/49": ("laser_aging", 187, 26),
    "dc3-leaf2:Ethernet1/49": ("connector", 186, 20),
    "dc2-leaf1:Ethernet1/30": ("fec_growth", 187, 15),
    "dc3-spine1:Ethernet1/3": ("laser_aging", 188, 24),
    # Early in their decline, so they rank below the first ten.
    "dc3-spine1:Ethernet1/4": ("connector", 199, 24),
    "dc1-leaf2:Ethernet1/5": ("fec_growth", 200, 20),
    "dc3-leaf1:Ethernet1/9": ("laser_aging", 198, 22),
}


@dataclass(frozen=True)
class Failure:
    day: int  # the optic's readings stop on this day
    signature: str  # connector, laser_aging, fec_growth, or sudden
    lead: int  # days of degradation before the failure


def optic_rng(optic_id: str) -> np.random.Generator:
    return np.random.default_rng([SEED, zlib.crc32(optic_id.encode())])


def inventory() -> list[dict]:
    """Every optic in the fleet: the leaf end of each access port and both ends of each link."""
    rows = []
    for site in fabric.SITES:
        for port in fabric.access_ports(site):
            rows.append(
                {
                    "optic_id": f"{port.leaf}:{port.port}",
                    "site": site,
                    "device": port.leaf,
                    "port": port.port,
                    "link_type": "access",
                    "peer": port.server,
                    "speed_gbps": port.speed_gbps,
                }
            )
        for row in fabric.interfaces(site):
            border = "border" in row["device"] or "border" in row["peer_device"]
            rows.append(
                {
                    "optic_id": f"{row['device']}:{row['interface']}",
                    "site": site,
                    "device": row["device"],
                    "port": row["interface"],
                    "link_type": "border-spine" if border else "leaf-spine",
                    "peer": f"{row['peer_device']}:{row['peer_interface']}",
                    "speed_gbps": row["speed_gbps"],
                }
            )
    return rows


def _model_for(row: dict) -> str:
    if row["link_type"] == "access":
        return "25G-SR-a" if zlib.crc32(row["optic_id"].encode()) % 2 == 0 else "25G-SR-b"
    return "100G-LR4-a" if row["link_type"] == "border-spine" else "100G-SR4-a"


def _lot_install(rng: np.random.Generator, lot: str) -> date:
    year, month = 2000 + int(lot[1:3]), int(lot[4:6])
    return date(year, month, 15) + timedelta(days=int(rng.integers(-20, 21)))


def _failure_for(rng: np.random.Generator) -> Failure:
    day = int(rng.integers(20, DAYS))
    lead = int(rng.integers(10, 31))
    u = rng.random()
    if u < SUDDEN_SHARE:
        return Failure(day, "sudden", 0)
    signature = ("connector", "laser_aging", "fec_growth")[int(rng.choice(3, p=[0.4, 0.3, 0.3]))]
    return Failure(day, signature, lead)


def build_fleet() -> tuple[list[dict], dict[str, Failure], set[str]]:
    """Assign models, lots, and install dates, then decide who fails and who is bait.

    The bait optics are healthy long runs that sit just above their low-power alarm, so a static
    threshold keeps tripping on them.
    """
    rng = np.random.default_rng(SEED)
    fleet = inventory()
    for row in fleet:
        spec = MODELS[_model_for(row)]
        row["model"] = spec.name
        codes = [lot for lot, _ in spec.lots]
        row["lot"] = str(rng.choice(codes, p=[share for _, share in spec.lots]))
        row["install_date"] = _lot_install(rng, row["lot"]).isoformat()

    planted = set(PLANTED)
    candidates = [
        r["optic_id"]
        for r in fleet
        if r["optic_id"] not in planted and r["model"] in ("25G-SR-a", "25G-SR-b", "100G-SR4-a")
    ]
    bait = {str(x) for x in rng.choice(candidates, size=BAIT_COUNT, replace=False)}

    failures: dict[str, Failure] = {}
    for row in fleet:
        oid = row["optic_id"]
        if oid in planted or oid in bait:
            continue
        bad = row["model"] == BAD_MODEL and row["lot"] == BAD_LOT
        if rng.random() < (BAD_LOT_FAIL_RATE if bad else BASE_FAIL_RATE):
            failures[oid] = _failure_for(rng)
    for oid, (signature, day, lead) in PLANTED.items():
        failures[oid] = Failure(day, signature, lead)
    return fleet, failures, bait


def site_ambient(site: str) -> np.ndarray:
    """A slow, shared swing in room temperature, so optics at one site drift together."""
    rng = np.random.default_rng([SEED, zlib.crc32(site.encode())])
    noise = rng.normal(0, 0.35, DAYS)
    ambient = np.zeros(DAYS)
    for i in range(1, DAYS):
        ambient[i] = 0.8 * ambient[i - 1] + noise[i]
    doy = np.array([(START + timedelta(days=i)).timetuple().tm_yday for i in range(DAYS)])
    seasonal = 2.0 * np.cos(2 * np.pi * (doy - 200) / 365)  # warmest in mid-July
    return ambient + seasonal


def simulate(
    row: dict, spec: ModelSpec, failure: Failure | None, bait: bool, ambient: np.ndarray
) -> dict[str, np.ndarray]:
    """Daily readings for one optic, up to (not including) the day it fails."""
    rng = optic_rng(row["optic_id"])
    n = DAYS if failure is None or failure.day >= DAYS else failure.day
    d = np.arange(n)

    rx_noise = 0.25 if bait else 0.10
    rx_mean = spec.rx_low_warn_dbm + 0.35 if bait else spec.rx_dbm + rng.normal(0, 0.5)
    tx_mean = spec.tx_dbm + rng.normal(0, 0.3)
    bias_mean = spec.bias_ma * (1 + rng.normal(0, 0.04))
    temp_mean = spec.temp_c + rng.normal(0, 1.0)
    fec_base = spec.fec_median * float(np.exp(rng.normal(0, 0.7)))

    rx = rx_mean + rng.normal(0, rx_noise, n)
    tx = tx_mean + rng.normal(0, 0.08, n)
    bias = bias_mean * (1 + rng.normal(0, 0.008, n))
    temp = temp_mean + ambient[:n] + rng.normal(0, 0.3, n)
    fec_mult = np.exp(rng.normal(0, 0.25, n))
    unc_lambda = np.full(n, 0.0004)

    # Rare harmless blips, such as a cleaning visit or a burst of noise, keep the data honest.
    blip = rng.random(n) < 0.003
    rx = rx - 1.5 * blip
    fec_mult = fec_mult * np.where(rng.random(n) < 0.004, 6.0, 1.0)

    if failure is not None and failure.signature != "sudden":
        p = np.clip((d - (failure.day - failure.lead)) / failure.lead, 0, 1)
        days_left = failure.day - d  # 1 on the last day with a reading
        if failure.signature == "connector":
            drop = rng.uniform(5.0, 8.5) * p**2
            rx = rx - drop
            fec_mult = fec_mult * np.exp(0.55 * drop)
            unc_lambda = unc_lambda + np.select([days_left == 1, days_left == 2], [6, 0.3], 0)
        elif failure.signature == "laser_aging":
            bias = bias * (1 + rng.uniform(0.18, 0.35) * p**1.5)
            temp = temp + rng.uniform(3.0, 7.0) * p**1.5
            tx = tx - rng.uniform(0.4, 1.2) * p**1.5
            fec_mult = fec_mult * np.exp(1.0 * p)
            unc_lambda = unc_lambda + np.where(days_left == 1, 2, 0)
        else:
            fec_mult = fec_mult * np.exp(np.log(rng.uniform(40, 400)) * p)
            rx = rx - 0.4 * p
            unc_lambda = unc_lambda + np.select(
                [days_left == 1, days_left == 2, days_left == 3], [40, 1.2, 0.1], 0
            )

    return {
        "rx_power_dbm": np.round(rx, 2),
        "tx_power_dbm": np.round(tx, 2),
        "tx_bias_ma": np.round(bias, 2),
        "temperature_c": np.round(temp, 1),
        "fec_corrected": rng.poisson(fec_base * fec_mult).astype(np.int64),
        "fec_uncorrected": rng.poisson(unc_lambda).astype(np.int64),
    }
