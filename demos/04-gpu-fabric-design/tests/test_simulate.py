import pytest

from aifabric import cluster as cl
from aifabric.simulate import simulate


@pytest.fixture(scope="module")
def c512():
    return cl.load(cl.CLUSTERS / "train-512.yaml")


@pytest.mark.parametrize(
    ("routing", "placement", "ratio"),
    [
        ("ecmp", "rail", 1.0),
        ("ecmp", "scattered", 4.0),
        ("spray", "rail", 1.0),
        ("spray", "scattered", 1.0),
    ],
)
def test_compare_ratios_at_1_to_1(c512, routing, placement, ratio):
    assert simulate(c512, routing, placement).ratio == pytest.approx(ratio)


def test_scattered_ecmp_hot_link_carries_four_flows(c512):
    r = simulate(c512, "ecmp", "scattered")
    assert r.busiest_load == 4
    assert r.cross_leaf_flows == 288
    assert r.step_ms == pytest.approx(80.0)


def test_rail_placement_keeps_most_flows_off_the_spines(c512):
    assert simulate(c512, "ecmp", "rail").cross_leaf_flows == 16


def test_failed_link_is_absorbed_by_headroom(c512):
    base = simulate(c512, "ecmp", "rail")
    _kind, leaf, uplink = base.busiest_link
    failed = simulate(c512, "ecmp", "rail", fail_link=(leaf, uplink))
    assert failed.ratio == pytest.approx(1.0)
    assert failed.busiest_link != base.busiest_link


def test_degraded_link_sets_the_pace_for_the_whole_job(c512):
    assert simulate(c512, "ecmp", "rail", degrade_link=(15, 4)).ratio == pytest.approx(2.0)


def test_spray_spreads_a_degraded_link_across_every_flow(c512):
    r = simulate(c512, "spray", "scattered", degrade_link=(0, 0))
    assert r.ratio == pytest.approx(1.12, abs=0.005)


def test_2_to_1_spray_is_fine_at_512_gpus(c512):
    c = cl.load(cl.CLUSTERS / "train-512-2to1.yaml")
    assert simulate(c, "spray", "scattered").ratio == pytest.approx(1.0)
    assert simulate(c, "ecmp", "scattered").ratio == pytest.approx(4.0)


@pytest.mark.parametrize(
    ("oversubscription", "routing", "ratio", "transceivers"),
    [
        (1, "spray", 1.0, 4096),
        (1.5, "spray", 1.0, 3648),
        (2, "spray", 1.19, 3392),
        (1.75, "spray", 1.09, 3520),
        (3, "spray", 1.81, 2816),
        (1, "ecmp", 6.0, 4096),
    ],
)
def test_the_1024_gpu_trade_off(oversubscription, routing, ratio, transceivers):
    from aifabric import design as dz

    c = cl.from_numbers(1024, oversubscription=oversubscription)
    assert simulate(c, routing, "scattered").ratio == pytest.approx(ratio, abs=0.005)
    assert dz.compute(c).transceivers == transceivers


def test_runs_repeat_exactly(c512):
    assert (
        simulate(c512, "ecmp", "scattered").summary()
        == simulate(c512, "ecmp", "scattered").summary()
    )


def test_bad_link_is_a_clear_error(c512):
    with pytest.raises(cl.SpecError, match="No such uplink"):
        simulate(c512, fail_link=(99, 0))


def test_charts_are_named_for_the_cluster(tmp_path, monkeypatch):
    from aifabric import simulate as sim

    monkeypatch.setattr(sim, "OUTPUT", tmp_path)
    c = cl.load(cl.CLUSTERS / "train-512-2to1.yaml")
    results = [sim.simulate(c, r, p) for r in sim.ROUTINGS for p in sim.PLACEMENTS]
    assert sim.save_compare_chart(results) == "output/routing-and-placement-train-512-2to1.png"
    assert sim.save_chart(results[1]) == "output/link-load-train-512-2to1-ecmp-scattered.png"
    assert (tmp_path / "routing-and-placement-train-512-2to1.png").exists()
