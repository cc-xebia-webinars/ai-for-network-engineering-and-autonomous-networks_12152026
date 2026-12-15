"""The limits Level 4 has to stay inside, and the checks that enforce them."""

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from ibn import paths
from ibn.intent import IntentError


class Guardrails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_devices_per_change: int = 1
    change_freeze: dict[str, str] = {}
    verify_before_change: bool = True
    verify_after_change: bool = True
    rollback_on_failure: bool = True


@dataclass
class GuardrailResult:
    name: str
    passed: bool
    detail: str


def parse_guardrails(text: str) -> Guardrails:
    try:
        return Guardrails.model_validate(yaml.safe_load(text) or {})
    except (ValidationError, yaml.YAMLError) as exc:
        raise IntentError([f"The guardrails file has a problem: {exc}"]) from exc


def load(path: Path | None = None) -> Guardrails:
    return parse_guardrails((path or paths.GUARDRAILS_FILE).read_text(encoding="utf-8"))


def regressions(before, after, fixes: list[str]) -> list[str]:
    """Problems a change causes: an intent it should fix still fails, or a passing one broke."""
    was_passing = {r.intent for r in before if r.passed}
    now = {r.intent: r for r in after}
    problems = [f"{n} still fails" for n in fixes if not now[n].passed]
    problems += [f"{n} broke" for n in was_passing if not now[n].passed]
    return problems


def check_blast_radius(change, rails: Guardrails) -> GuardrailResult:
    count = len(change.devices)
    ok = count <= rails.max_devices_per_change
    return GuardrailResult(
        "blast radius", ok, f"{count} device(s), limit {rails.max_devices_per_change}"
    )


def check_freeze(change, rails: Guardrails) -> GuardrailResult:
    frozen = {d: rails.change_freeze[d] for d in change.devices if d in rails.change_freeze}
    if frozen:
        device, reason = next(iter(frozen.items()))
        return GuardrailResult("change freeze", False, f"{device} is frozen: {reason}")
    return GuardrailResult("change freeze", True, "no device in this change is frozen")


def check_pre_change(change, rails: Guardrails, before, after_in_memory) -> GuardrailResult:
    if not rails.verify_before_change:
        return GuardrailResult("pre-change verification", True, "turned off")
    problems = regressions(before, after_in_memory, change.fixes)
    if problems:
        return GuardrailResult("pre-change verification", False, "; ".join(problems))
    return GuardrailResult(
        "pre-change verification", True, f"in the model, {', '.join(change.fixes)} pass"
    )
