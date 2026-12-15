"""Pins every number the README quotes about the intent, compile, verify, and assure steps."""

import json
import subprocess
import sys

import pytest
import yaml

from ibn import audit, guardrails, hook, paths, remediate, server, store, validate
from ibn.assure import assess
from ibn.intent import IntentError, parse_intent, validate_text
from ibn.verify import verify_configs


def test_validate_accepts_the_shipped_intent():
    assert validate.main([]) == 0
    intent = validate_text(paths.INTENT_FILE.read_text())
    assert len(intent.reachability) == 2 and len(intent.isolation) == 1


@pytest.mark.parametrize(
    "text, message",
    [
        (
            "site: dc1\nreachability:\n- {name: a, from: web, to: nowhere, service: tcp/80}",
            "nowhere",
        ),
        (
            "site: dc1\nreachability:\n- {name: a, from: web, to: app, service: http}",
            "isn't a service",
        ),
        (
            (
                "site: dc1\nreachability:\n- {name: a, from: web, to: app, service: tcp/80}\n"
                "isolation:\n- {name: a, from: dev, to: payments}"
            ),
            "must be unique",
        ),
        ("site: dc9", "Unknown site"),
        ("site: dc1\nreachablity: []", "unknown field"),
    ],
)
def test_validate_explains_problems_in_plain_english(text, message):
    with pytest.raises(IntentError) as err:
        parse_intent(text)
    assert message in " ".join(err.value.problems)


def test_compile_writes_nine_configs_with_acl_lines(compiled, workdir):
    assert len(compiled) == 9
    assert len(list(paths.BUILD_DIR.glob("*.cfg"))) == 9
    leaf3, leaf5 = compiled["dc1-leaf3"], compiled["dc1-leaf5"]
    assert "ip access-list SEG-APP" in leaf3
    assert "10 permit tcp 10.1.20.0/24 10.1.30.0/24 eq 5432" in leaf3
    assert "filter SEG-DEV term 30 then discard" in leaf5
    assert "term 10 from destination-port 5432" not in leaf5.split("SEG-DEV")[0]
    assert len(compiled["dc1-spine1"].splitlines()) == 55


def test_verify_passes_before_deploy_with_evidence(compiled, intent):
    results = verify_configs(intent, compiled)
    assert [r.intent for r in results] == [
        "web-to-app",
        "app-to-payments",
        "dev-never-reaches-payments",
        "min_uplinks_per_leaf",
        "max_uplink_utilization_pct",
    ]
    assert all(r.passed and r.evidence for r in results)
    by_name = {r.intent: r.evidence for r in results}
    assert by_name["web-to-app"].startswith("leaf1 > spine1 > leaf3; SEG-WEB line 10")
    assert "all 6 leaves have 2 uplinks" in by_name["min_uplinks_per_leaf"]
    assert "53% (limit 70%)" in by_name["max_uplink_utilization_pct"]


def test_deploy_stores_running_state(deployed):
    conn = store.connect()
    assert len(store.load_configs(conn)) == 9
    assert conn.execute("SELECT COUNT(*) FROM interface_state WHERE admin='up'").fetchone()[0] == 28
    assert max(store.load_utilization(conn).values()) == 53


def test_drift_then_assure_finds_exactly_two_violations(drifted, intent):
    conn = store.connect()
    results, running, intended = assess(intent, conn)
    failed = {r.intent: r for r in results if not r.passed}
    assert set(failed) == {"dev-never-reaches-payments", "min_uplinks_per_leaf"}
    assert "leaf5 SEG-DEV line 5 permit ip any any" in failed["dev-never-reaches-payments"].evidence
    assert "leaf2 has 1 of 2 uplinks up" in failed["min_uplinks_per_leaf"].evidence
    assert [d for d in intended if running[d] != intended[d]] == ["dc1-leaf2", "dc1-leaf5"]


def test_level_2_changes_nothing(drifted, intent):
    before = store.load_configs(store.connect())
    outcome = remediate.run(2, quiet=True)
    assert store.load_configs(store.connect()) == before
    assert len(outcome.remaining) == 2
    assert [e["decision"] for e in outcome.entries] == ["recommended", "recommended"]


def test_level_3_applies_what_a_person_approves(drifted, monkeypatch):
    answers = iter(["y", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    outcome = remediate.run(3, quiet=True)
    decisions = [(e["decision"], e["device"]) for e in outcome.entries]
    assert decisions == [
        ("approved", "dc1-leaf5"),
        ("applied", "dc1-leaf5"),
        ("declined", "dc1-leaf2"),
    ]
    assert outcome.remaining == ["min_uplinks_per_leaf"]


def test_level_4_fixes_leaf5_and_escalates_the_frozen_leaf2(drifted):
    outcome = remediate.run(4, quiet=True)
    by_device = {e["device"]: e for e in outcome.entries}
    assert by_device["dc1-leaf5"]["decision"] == "applied"
    assert by_device["dc1-leaf2"]["decision"] == "escalated"
    assert "CHG-1042" in by_device["dc1-leaf2"]["reason"]
    assert outcome.remaining == ["min_uplinks_per_leaf"]
    logged = [json.loads(line) for line in paths.AUDIT_PATH.read_text().splitlines()]
    assert len(logged) == 2 and all(e["level"] == 4 and e["ts"].endswith("Z") for e in logged)
    assert audit.read(outcome.run) == logged


def test_fresh_resets_the_scenario_between_levels(drifted):
    remediate.run(4, quiet=True)
    outcome = remediate.run(4, fresh=True, quiet=True)
    assert [e["decision"] for e in outcome.entries] == ["applied", "escalated"]


def test_a_change_that_fails_post_verification_is_rolled_back(drifted, intent):
    """The injected change claims to fix the leaf5 filter but leaves the permit-all term in."""
    conn = store.connect()
    results, running, _ = assess(intent, conn)
    broken = running["dc1-leaf5"] + "# a note that doesn't fix anything\n"
    change = remediate.Change(
        ["dc1-leaf5"],
        ["dev-never-reaches-payments"],
        {"dc1-leaf5": broken},
        "",
        {"dc1-leaf5": running["dc1-leaf5"]},
    )
    rails = guardrails.load()
    applied, reason = remediate.apply_with_rollback(conn, change, intent, rails, results)
    assert not applied
    assert "dev-never-reaches-payments still fails" in reason and "rolled back" in reason
    assert store.load_configs(conn)["dc1-leaf5"] == running["dc1-leaf5"]


def test_guardrail_blast_radius_limits_a_change_to_one_device():
    two = remediate.Change(["dc1-leaf5", "dc1-leaf6"], [], {})
    assert not guardrails.check_blast_radius(two, guardrails.load()).passed


def test_hook_rejects_an_invalid_intent_and_accepts_a_valid_one(tmp_path):
    intent_dir = tmp_path / "intent"
    intent_dir.mkdir()
    target = intent_dir / "fabric-intent.yaml"
    payload = {"tool_input": {"file_path": str(target)}}

    target.write_text("site: dc1\nreachability:\n- {name: a, from: web, to: x, service: tcp/80}\n")
    code, message = hook.check(payload, intent_dir)
    assert code == 2 and "isn't a valid intent file" in message

    target.write_text(paths.INTENT_FILE.read_text())
    assert hook.check(payload, intent_dir) == (0, "")

    other = {"tool_input": {"file_path": str(tmp_path / "notes.md")}}
    assert hook.check(other, intent_dir) == (0, "")


def test_hook_runs_as_a_command_and_stays_quiet_when_the_file_is_valid():
    """Claude Code runs the hook as a process, so test it that way once."""
    payload = json.dumps({"tool_input": {"file_path": str(paths.INTENT_FILE)}})
    done = subprocess.run(
        [sys.executable, "-m", "ibn.hook"],
        input=payload,
        text=True,
        capture_output=True,
        cwd=paths.PROJECT,
        check=False,
    )
    assert done.returncode == 0 and done.stderr == "" and done.stdout == ""


def test_check_intent_catches_the_dev_to_payments_conflict():
    current = server.current_intent()
    ok = {
        **current,
        "reachability": [
            *current["reachability"],
            {"name": "web-to-payments", "from": "web", "to": "payments", "service": "tcp/443"},
        ],
    }
    answer = server.check_intent(yaml.safe_dump(ok, sort_keys=False))
    assert answer["valid"] and answer["conflicts"] == []
    assert all(r["status"] == "PASS" for r in answer["results"]) and len(answer["results"]) == 6

    bad = {
        **ok,
        "reachability": [
            *ok["reachability"],
            {"name": "dev-to-payments", "from": "dev", "to": "payments", "service": "tcp/5432"},
        ],
    }
    answer = server.check_intent(yaml.safe_dump(bad, sort_keys=False))
    assert not answer["valid"]
    assert "dev-never-reaches-payments" in answer["conflicts"][0]
    failed = [r for r in answer["results"] if r["status"] == "FAIL"]
    assert [r["intent"] for r in failed] == ["dev-never-reaches-payments"]


def test_server_tools_are_read_only_and_small():
    assert [s["name"] for s in server.segments()] == ["web", "app", "payments", "dev"]
    assert server.intent_schema()["properties"]["site"]
    assert server.check_intent("not: [valid")["valid"] is False
