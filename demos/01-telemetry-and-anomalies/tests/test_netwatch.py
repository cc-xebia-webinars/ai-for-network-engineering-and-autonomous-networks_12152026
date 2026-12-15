"""Pins every number the README quotes, so a change to the simulator can't quietly alter the story."""

import asyncio

import pandas as pd

from netwatch import data, fabric, scoring, server, thresholds


def at(text):
    return pd.Timestamp(text, tz="UTC")


def test_fabric_has_28_interfaces(samples):
    assert len(fabric.interfaces("dc1")) == 28
    assert samples.groupby(["device", "interface"]).ngroups == 28


def test_raw_data_size():
    conn = data.connect()
    rows = conn.execute("SELECT COUNT(*) FROM raw_telemetry").fetchone()[0]
    conn.close()
    assert rows == 282_016  # 28 interfaces x 10,080 samples, minus the 224 the collector missed


def test_clean_samples_cover_a_complete_grid(samples):
    assert len(samples) == 282_240
    assert samples["ts"].min() == at("2026-10-05 00:00")
    assert samples["ts"].max() == at("2026-11-08 23:55")
    assert (samples["ts"].dt.minute % 5 == 0).all()


def test_readiness_finds_four_problem_types(findings):
    found, _ = findings
    assert set(found) == {
        "Interface names don't match the inventory",
        "Clock skew",
        "Collection gap",
        "Counter reset",
    }


def test_readiness_naming(findings):
    found, extras = findings
    naming = found["Interface names don't match the inventory"]
    assert naming.devices == "leaf2, leaf5, leaf6"
    assert naming.rows == 60_432
    assert round(extras["join_loss_pct"]) == 21


def test_readiness_clock_skew_is_seven_minutes(findings):
    found, extras = findings
    assert extras["skew"]["device"] == "dc1-leaf6"
    assert extras["skew"]["minutes"] == 7
    assert extras["skew"]["correlation"] > 0.95
    assert found["Clock skew"].rows == 20_144


def test_readiness_gap_and_reset(findings, samples):
    found, extras = findings
    assert found["Collection gap"].rows == 224
    assert found["Counter reset"].devices == "spine1"
    assert found["Counter reset"].rows == 7
    assert round(extras["naive_min_util"]) == -159_007
    assert samples["util_pct"].min() >= 0
    gap = samples[
        (samples["ts"] >= at("2026-11-04 11:20")) & (samples["ts"] < at("2026-11-04 12:00"))
    ]
    assert gap["rx_power_dbm"].isna().all()
    assert (
        samples["util_pct"].isna().sum() == 280
    )  # per port: first sample, 8 empty, and the one after the gap


def test_static_alert_counts(alerts):
    table, raw = alerts
    counts = table["rule"].value_counts().to_dict()
    assert len(table) == 86
    assert counts == {
        "High utilization (> 80%)": 56,
        "Errors (> 50 per 5 min)": 15,
        "Discards (> 100 per 5 min)": 14,
        "Low rx power (< -10 dBm)": 1,
    }
    assert sum(raw.values()) == 2_120


def test_static_scoring(alerts, events):
    result = thresholds.score(alerts[0], events)
    assert (result["real"], result["false"], result["false_in_backups"]) == (30, 56, 56)
    assert result["found"] == ["P1", "P2"]
    assert result["missed"] == ["Unplanned backup"]
    assert result["first"]["P2"] == at("2026-11-07 03:45")


def test_unplanned_backup_stays_under_the_static_rule(samples):
    surge = samples[
        (samples["device"] == "dc1-leaf3")
        & (samples["ts"] >= at("2026-11-05 14:00"))
        & (samples["ts"] < at("2026-11-05 15:30"))
    ]
    assert surge["util_pct"].max() < 80


def test_baseline_ignores_backups_and_catches_the_surge(base_week, events):
    flagged = base_week[base_week["flag"]]
    busy = flagged[flagged["util_pct_flag"]]
    assert len(scoring.in_events(busy, events[events["is_problem"] == 0])) == 0
    first = scoring.first_detection(events, flagged)
    assert first["P3"] == at("2026-11-05 14:00")
    assert first["P2"] == at("2026-11-05 03:20")


def test_surge_peak_across_all_four_ports(base_week, events):
    flagged = base_week[base_week["flag"]]
    surge = scoring.in_events(flagged, events[events["event_id"] == "P3"])
    assert len(surge) == 72
    assert round(surge["util_pct"].max(), 1) == 78.2


def test_baseline_flag_counts(base_week):
    flagged = base_week[base_week["flag"]]
    counts = {m: int((flagged[f"{m}_flag"]).sum()) for m in ("util_pct", "errors", "discards")}
    assert counts == {"util_pct": 72, "errors": 933, "discards": 112}
    assert int(flagged["rx_power_dbm_flag"].sum()) == 1_086


def test_forest_and_baseline_overlap(base_week, forest_week):
    both = int((base_week["flag"] & forest_week["flag"]).sum())
    assert both == 1_155
    assert int((base_week["flag"] & ~forest_week["flag"]).sum()) == 115
    assert int((~base_week["flag"] & forest_week["flag"]).sum()) == 30


def test_forest_catches_the_slow_burn_before_the_baseline(forest_week, events):
    first = scoring.first_detection(events, forest_week[forest_week["flag"]])
    assert first["P2"] == at("2026-11-05 00:10")
    assert first["P1"] == at("2026-11-03 21:40")


def test_three_incidents(result):
    incidents = result["incidents"]
    assert len(incidents) == 3
    assert result["real_incidents"] == 3
    assert incidents["root_device"].tolist() == ["dc1-spine2", "dc1-leaf4", "dc1-leaf3"]
    assert incidents.loc[0, "interfaces"] == 14
    assert incidents.loc[0, "probable_root_cause"].startswith("dc1-spine2 (7 of 14")
    assert incidents.loc[1, "probable_root_cause"] == "dc1-leaf4 Ethernet1/49"


def test_slow_burn_lead_time(result):
    gradual = "P2"
    lead = result["static"]["first"][gradual] - result["first"][gradual]
    assert round(lead / pd.Timedelta(hours=1)) == 52


def test_server_tools(samples):
    assert [d["device"] for d in server.list_devices()][:2] == ["dc1-spine1", "dc1-spine2"]
    assert len(server.topology()) == 14
    short = server.interface_metrics("dc1-leaf2", "Eth1/49", "2026-11-03T21:00", "2026-11-03T23:00")
    assert short["interface"] == "Ethernet1/49" and len(short["rows"]) == 24
    daily = server.interface_metrics("dc1-leaf6", "et-0/0/48.0", "2026-11-03", "2026-11-04")
    assert daily["resolution"] == "1 hour" and len(daily["rows"]) == 24
    assert next(i["probable_root_cause"] for i in server.incidents()).startswith("dc1-spine2")
    storm = server.anomalies("2026-11-03", "2026-11-04")
    assert len(storm) == 14
    assert len(server.anomalies("2026-11-03", "2026-11-04", device="dc1-spine2")) == 7


def test_server_errors_are_helpful_and_tools_are_read_only():
    import pytest
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError, match="Unknown device"):
        server.interface_metrics("dc1-nope", "Ethernet1/1", "2026-11-03", "2026-11-04")
    with pytest.raises(ToolError, match="Interfaces:"):
        server.interface_metrics("dc1-leaf1", "Ethernet9/9", "2026-11-03", "2026-11-04")
    tools = asyncio.run(server.server.list_tools())
    assert len(tools) == 5
    assert all(t.annotations.read_only_hint for t in tools)
