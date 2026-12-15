import asyncio
import sqlite3

import pytest

from optics import common, server
from optics.common import DB_PATH, POLICY_PATH
from optics.rule import score

TOP_10 = [
    "dc1-leaf4:Ethernet1/12",
    "dc1-leaf6:et-0/0/48",
    "dc2-leaf4:Ethernet1/49",
    "dc2-spine2:Ethernet1/4",
    "dc3-leaf5:et-0/0/7",
    "dc1-leaf3:Ethernet1/12",
    "dc1-border1:Ethernet1/49",
    "dc3-leaf2:Ethernet1/49",
    "dc2-leaf1:Ethernet1/30",
    "dc3-spine1:Ethernet1/3",
]


def test_dataset_sizes(panel):
    conn = sqlite3.connect(DB_PATH)
    assert conn.execute("SELECT COUNT(*) FROM optics").fetchone()[0] == 948
    assert conn.execute("SELECT COUNT(DISTINCT date) FROM readings").fetchone()[0] == 180
    assert conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0] == 164_511
    assert conn.execute("SELECT COUNT(*) FROM failures").fetchone()[0] == 78
    assert conn.execute("SELECT MIN(date), MAX(date) FROM readings").fetchone() == (
        "2026-05-06",
        "2026-11-01",
    )
    sudden = conn.execute("SELECT COUNT(*) FROM failures WHERE signature='sudden'").fetchone()[0]
    assert sudden == 12
    assert {m for (m,) in conn.execute("SELECT DISTINCT model FROM optics")} == {
        "25G-SR-a",
        "25G-SR-b",
        "100G-SR4-a",
        "100G-LR4-a",
    }


def test_bad_lot_fails_more_often():
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT COUNT(*), COUNT(f.optic_id) FROM optics o LEFT JOIN failures f USING (optic_id)"
        " WHERE o.model = '25G-SR-b' AND o.lot = 'L24-11'"
    ).fetchone()
    assert row == (139, 35)


def test_static_rule_metrics(panel):
    result = score(panel)
    assert result["failures"] == 78
    assert result["caught"] == 61
    assert result["caught_3plus"] == 4
    assert result["median_warning_days"] == 1
    assert result["alarmed_optics"] == 136
    assert result["false_alarm_optics"] == 75
    assert result["chronic_false_optics"] == 20


def test_random_split_is_inflated(evaluation):
    assert evaluation["random_ap"] == pytest.approx(0.87, abs=0.01)
    assert evaluation["time_ap"] == pytest.approx(0.74, abs=0.01)
    assert evaluation["random_ap"] > evaluation["time_ap"] + 0.1


def test_weekly_metrics(evaluation):
    model, rule = evaluation["model"], evaluation["rule"]
    assert model["failures"] == 28
    assert model["weekly_hits"] == [6, 1, 5, 2, 1, 1, 1]
    assert model["precision_at_10"] == pytest.approx(0.243, abs=0.001)
    assert model["caught_3plus"] == 14
    assert model["median_warning"] == 7
    assert rule["precision_at_10"] == pytest.approx(0.086, abs=0.001)
    assert rule["caught_3plus"] == 0
    assert rule["median_warning"] == 1
    assert evaluation["perfect"]["precision_at_10"] == pytest.approx(0.4)


def test_this_weeks_top_ten():
    ranking = server.risk_ranking(10)
    assert ranking["as_of"] == "2026-11-01"
    assert [o["optic_id"] for o in ranking["optics"]] == TOP_10
    assert all(1 <= len(o["reasons"]) <= 3 for o in ranking["optics"])
    conn = sqlite3.connect(DB_PATH)
    assert conn.execute("SELECT COUNT(*) FROM risk_ranking").fetchone()[0] == 20


def test_top_ten_contains_conflicts_and_payments():
    result = server.drain_impact(TOP_10)
    assert result["breaks_redundancy"]
    pairs = {(c["type"], tuple(c["optics"])) for c in result["conflicts"]}
    assert (
        "both_uplinks_of_leaf",
        ("dc2-leaf4:Ethernet1/49", "dc2-spine2:Ethernet1/4"),
    ) in pairs
    assert (
        "both_links_of_server",
        ("dc1-leaf3:Ethernet1/12", "dc1-leaf4:Ethernet1/12"),
    ) in pairs
    payments = {o["optic_id"] for o in result["optics"] if o["payments_leaf"]}
    assert payments == {"dc3-leaf5:et-0/0/7", "dc1-leaf6:et-0/0/48"}


def test_drain_impact_known_pair():
    result = server.drain_impact(["dc2-leaf4:Ethernet1/49", "dc2-spine2:Ethernet1/4"])
    assert result["breaks_redundancy"]
    assert result["conflicts"][0]["type"] == "both_uplinks_of_leaf"
    assert "keeps one of two uplinks" in result["optics"][0]["effect"]
    safe = server.drain_impact(["dc2-leaf4:Ethernet1/49", "dc1-leaf3:Ethernet1/12"])
    assert not safe["breaks_redundancy"]
    same_spine = server.drain_impact(["dc3-spine1:Ethernet1/3", "dc3-spine1:Ethernet1/4"])
    assert same_spine["conflicts"][0]["type"] == "same_spine_on_both_leaves_of_pair"


def test_drain_impact_unknown_optic():
    with pytest.raises(server.ToolError):
        server.drain_impact(["dc9-leaf1:Ethernet1/1"])


def test_optic_history_is_compact():
    history = server.optic_history("dc2-leaf4:Ethernet1/49", days=30)
    assert len(history["rows"]) == 30
    assert history["rows"][-1][0] == "2026-11-01"
    assert len(history["columns"]) == len(history["rows"][0])
    with pytest.raises(server.ToolError):
        server.optic_history("nope")


def test_policy_tool_returns_the_file():
    assert server.maintenance_policy() == POLICY_PATH.read_text(encoding="utf-8")
    assert "at most 4 swaps" in server.maintenance_policy().lower()


def test_ranking_without_table_explains_what_to_run(tmp_path, monkeypatch):
    from optics import seed

    path = tmp_path / "optics.db"
    seed.build(path)
    monkeypatch.setattr(server, "connect", lambda: common.connect(path))
    with pytest.raises(server.ToolError, match="optics.explain"):
        server.risk_ranking()


def test_server_registers_four_tools():
    tools = asyncio.run(server.server.list_tools())
    assert {t.name for t in tools} == {
        "risk_ranking",
        "optic_history",
        "drain_impact",
        "maintenance_policy",
    }
