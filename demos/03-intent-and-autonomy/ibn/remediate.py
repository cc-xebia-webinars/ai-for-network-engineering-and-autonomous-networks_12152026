"""One controller, three autonomy levels.

Level 2 recommends, Level 3 asks a person before it acts, and Level 4 acts alone only when
every guardrail passes. Everything else is identical, so the demo shows that autonomy is a
policy decision applied to the same loop.
"""

import argparse
import sys
import uuid
from dataclasses import dataclass, field

from rich.panel import Panel
from rich.table import Table

from ibn import audit, drift, guardrails, store
from ibn import deploy as deployer
from ibn.assure import assess, unified
from ibn.guardrails import GuardrailResult, Guardrails
from ibn.intent import Intent, IntentError, load_intent
from ibn.model import Network
from ibn.ui import console, diff_text
from ibn.verify import verify_all

LEVELS = {
    2: "partial automation: the system recommends, people act",
    3: "conditional autonomy: the system acts once a person approves",
    4: "high autonomy: the system acts within guardrails and escalates the rest",
}


@dataclass
class Change:
    """Everything needed to restore intent on the devices in this change."""

    devices: list[str]
    fixes: list[str]
    new: dict[str, str]  # the intended config for each device
    diff: str = ""
    old: dict[str, str] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return ", ".join(self.devices)


def plan_changes(results, running: dict[str, str], intended: dict[str, str]):
    """One change per device with a violation. Returns (changes, violations nobody can fix)."""
    by_device: dict[str, list[str]] = {}
    unfixable = []
    for r in (r for r in results if not r.passed):
        fixable = [d for d in r.devices if running.get(d) != intended.get(d)]
        for device in fixable:
            by_device.setdefault(device, []).append(r.intent)
        if not fixable:
            unfixable.append(r.intent)
    changes = [
        Change([d], fixes, {d: intended[d]}, unified(d, running[d], intended[d]), {d: running[d]})
        for d, fixes in by_device.items()
    ]
    return changes, unfixable


def with_change(running: dict[str, str], change: Change) -> dict[str, str]:
    return {**running, **change.new}


def apply_change(conn, change: Change, site: str) -> None:
    for device, text in change.new.items():
        store.save_config(conn, device, text, site)


def revert_change(conn, change: Change, site: str) -> None:
    for device, text in change.old.items():
        store.save_config(conn, device, text, site)


def apply_with_rollback(conn, change: Change, intent: Intent, rails: Guardrails, before):
    """Apply, verify, and undo if the network is worse off. Returns (applied, reason)."""
    apply_change(conn, change, intent.site)
    running = store.load_configs(conn)
    after = verify_all(intent, Network(intent.site, running), store.load_utilization(conn))
    problems = guardrails.regressions(before, after, change.fixes)
    if problems and rails.rollback_on_failure:
        revert_change(conn, change, intent.site)
        return False, "post-change verification failed (" + "; ".join(problems) + "), rolled back"
    if problems:
        return True, "applied, but verification found: " + "; ".join(problems)
    return True, "verified after the change: " + ", ".join(change.fixes) + " restored"


def _ask(device: str) -> bool:
    try:
        return input(f"Apply this change to {device}? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


@dataclass
class Outcome:
    run: str
    changes: list[Change]
    remaining: list[str]
    entries: list[dict]


def run(level: int, fresh: bool = False, quiet: bool = False) -> Outcome:
    intent = load_intent()
    rails = guardrails.load()
    if fresh:
        deployer.deploy()
        drift.apply_drift()
    conn = store.connect()
    run_id = uuid.uuid4().hex[:8]

    def log(decision: str, change_label: str, fixes: list[str], reason: str) -> None:
        audit.record(run_id, level, decision, change_label, fixes, reason)

    def say(*args) -> None:
        if not quiet:
            console.print(*args)

    results, running, intended = assess(intent, conn)
    changes, unfixable = plan_changes(results, running, intended)
    say(Panel(f"Level {level}: {LEVELS[level]}", title="Remediation", title_align="left"))
    if not any(not r.passed for r in results):
        say("[green]Every intent already holds. Nothing to do.[/green]")
    for name in unfixable:
        log("escalated", "-", [name], "no config change on any device restores this intent")

    for change in changes:
        say(
            Panel(
                diff_text(change.diff),
                title=f"{change.label}  fixes {', '.join(change.fixes)}",
                title_align="left",
            )
        )
        if level == 2:
            log("recommended", change.label, change.fixes, "this diff restores the intent")
            say(f"[cyan]Recommended for {change.label}. Nothing was changed.[/cyan]")
        elif level == 3:
            if _ask(change.label):
                log("approved", change.label, change.fixes, "a person approved at the prompt")
                apply_change(conn, change, intent.site)
                log("applied", change.label, change.fixes, "applied after approval")
                say(f"[green]Applied to {change.label}.[/green]")
            else:
                log("declined", change.label, change.fixes, "a person declined at the prompt")
                say(f"[yellow]Skipped {change.label}.[/yellow]")
        else:
            after = verify_all(
                intent,
                Network(intent.site, with_change(running, change)),
                store.load_utilization(conn),
            )
            checks = [
                guardrails.check_blast_radius(change, rails),
                guardrails.check_freeze(change, rails),
                guardrails.check_pre_change(change, rails, results, after),
            ]
            _show_checks(checks, say)
            failed = [c for c in checks if not c.passed]
            if failed:
                reason = "; ".join(f"{c.name}: {c.detail}" for c in failed)
                log("escalated", change.label, change.fixes, f"needs a person. {reason}")
                say(f"[bold yellow]Escalated {change.label} to a person.[/bold yellow]")
                continue
            applied, reason = apply_with_rollback(conn, change, intent, rails, results)
            log("applied" if applied else "rolled_back", change.label, change.fixes, reason)
            say(
                f"[green]Applied to {change.label}.[/green] {reason}"
                if applied
                else f"[red]{change.label}: {reason}[/red]"
            )

    final, _, _ = assess(intent, conn)
    conn.close()
    remaining = [r.intent for r in final if not r.passed]
    entries = audit.read(run_id)
    holding = len(final) - len(remaining)
    say(
        f"[bold]{holding} of {len(final)} intents hold; {len(remaining)} violation(s) remain.[/bold]"
    )
    for r in (r for r in final if not r.passed):
        say(f"  [red]FAIL[/red] {r.intent}: {r.evidence}")
    say(_audit_table(entries))
    return Outcome(run_id, changes, remaining, entries)


def _show_checks(checks: list[GuardrailResult], say) -> None:
    table = Table(title="Guardrails", title_justify="left", expand=True)
    table.add_column("")
    table.add_column("Check", no_wrap=True)
    table.add_column("Detail", ratio=1)
    for c in checks:
        table.add_row("[green]pass[/green]" if c.passed else "[red]FAIL[/red]", c.name, c.detail)
    say(table)


def _audit_table(entries: list[dict]) -> Table:
    table = Table(
        title="Audit log for this run (data/audit.jsonl)", title_justify="left", expand=True
    )
    for col, kwargs in (
        ("Time (UTC)", {"no_wrap": True}),
        ("Decision", {"no_wrap": True}),
        ("Device", {"no_wrap": True}),
        ("Reason", {"ratio": 1}),
    ):
        table.add_column(col, **kwargs)
    for e in entries:
        table.add_row(e["ts"][11:19], e["decision"], e["device"], e["reason"])
    return table


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Remediate drift at autonomy level 2, 3, or 4.")
    parser.add_argument("--level", type=int, choices=sorted(LEVELS), required=True)
    parser.add_argument(
        "--fresh", action="store_true", help="redeploy the intent and re-create the drift first"
    )
    args = parser.parse_args(argv)
    try:
        run(args.level, args.fresh)
    except (IntentError, FileNotFoundError) as exc:
        console.print(f"[red]{exc}[/red]")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
