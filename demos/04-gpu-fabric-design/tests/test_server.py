import pytest
from mcp.server.mcpserver.exceptions import ToolError

from aifabric import server


def test_design_fabric_for_1024_gpus():
    out = server.design_fabric(gpus=1024)
    assert out["leaves"] == 32
    assert out["spines"] == 16
    assert out["transceivers"] == 4096
    assert out["leaf_ports_down_up"] == "32/32"


def test_design_fabric_needs_three_tiers():
    with pytest.raises(ToolError, match="third tier"):
        server.design_fabric(gpus=4096)


def test_design_fabric_rejects_odd_gpu_counts():
    with pytest.raises(ToolError, match="multiple of gpus_per_server"):
        server.design_fabric(gpus=100)


def test_simulate_allreduce():
    out = server.simulate_allreduce(gpus=512, routing="ecmp", placement="scattered")
    assert out["ratio_to_ideal"] == 4.0
    assert out["busiest_link_flows"] == 4
    assert out["transceivers"] == 2048
    ok = server.simulate_allreduce(
        gpus=1024, oversubscription=2, routing="spray", placement="scattered"
    )
    assert ok["ratio_to_ideal"] == pytest.approx(1.19, abs=0.005)


def test_simulate_allreduce_rejects_unknown_routing():
    with pytest.raises(ToolError, match="routing"):
        server.simulate_allreduce(gpus=512, routing="magic")


def test_list_cluster_specs():
    files = [s["file"] for s in server.list_cluster_specs()]
    assert files == ["clusters/train-512-2to1.yaml", "clusters/train-512.yaml"]


def test_every_tool_is_read_only():
    import asyncio

    tools = asyncio.run(server.server.list_tools())
    assert {t.name for t in tools} == {"design_fabric", "simulate_allreduce", "list_cluster_specs"}
    assert all(t.annotations.read_only_hint for t in tools)
