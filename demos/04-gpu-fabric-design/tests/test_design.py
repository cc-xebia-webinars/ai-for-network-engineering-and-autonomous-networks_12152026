import pytest

from aifabric import cluster as cl
from aifabric import design as dz


def test_512_gpus_at_1_to_1():
    d = dz.compute(cl.load(cl.CLUSTERS / "train-512.yaml"))
    assert (d.gpus, d.servers, d.rails) == (512, 64, 8)
    assert (d.down_ports, d.up_ports) == (32, 32)
    assert (d.leaves_per_rail, d.leaves, d.spines) == (2, 16, 8)
    assert (d.gpu_links, d.spine_links, d.transceivers) == (512, 512, 2048)
    assert d.bisection_tbps == 102.4
    assert d.bisection_per_gpu_gbps == 400.0


def test_512_gpus_at_2_to_1():
    d = dz.compute(cl.load(cl.CLUSTERS / "train-512-2to1.yaml"))
    assert (d.down_ports, d.up_ports) == (42, 21)
    assert (d.leaves, d.spines) == (16, 6)
    assert (d.gpu_links, d.spine_links, d.transceivers) == (512, 336, 1696)
    assert d.bisection_tbps == 67.2
    assert d.bisection_per_gpu_gbps == 262.5
    assert round(d.as_built_oversubscription, 2) == 1.52


def test_1024_gpus():
    d = dz.compute(cl.from_numbers(1024))
    assert (d.leaves_per_rail, d.leaves, d.spines) == (4, 32, 16)
    assert d.transceivers == 4096


def test_two_tiers_stop_at_2048_gpus():
    assert dz.compute(cl.from_numbers(2048)).leaves == 64
    with pytest.raises(dz.NeedsThreeTiers, match="third tier"):
        dz.compute(cl.from_numbers(4096))


def test_side_by_side_table_has_a_column_per_spec(capsys):
    spec_1, spec_2 = (str(cl.CLUSTERS / n) for n in ("train-512.yaml", "train-512-2to1.yaml"))
    assert dz.main([spec_1, spec_2]) == 0
    out = capsys.readouterr().out
    assert "train-512" in out and "train-512-2to1" in out


def test_bad_specs_are_rejected():
    with pytest.raises(cl.SpecError):
        cl.from_numbers(100, gpus_per_server=8)
    with pytest.raises(cl.SpecError):
        cl.load(cl.CLUSTERS / "missing.yaml")
