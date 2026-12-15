"""An append-only record of every decision the controller makes, one JSON object per line."""

import json
from datetime import UTC, datetime

from ibn import paths


def record(run: str, level: int, decision: str, device: str, intents: list[str], reason: str):
    entry = {
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run": run,
        "level": level,
        "decision": decision,
        "device": device,
        "intents": intents,
        "reason": reason,
    }
    paths.AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with paths.AUDIT_PATH.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry) + "\n")
    return entry


def read(run: str | None = None) -> list[dict]:
    if not paths.AUDIT_PATH.exists():
        return []
    lines = paths.AUDIT_PATH.read_text(encoding="utf-8").splitlines()
    entries = [json.loads(line) for line in lines if line.strip()]
    return [e for e in entries if run is None or e["run"] == run]
