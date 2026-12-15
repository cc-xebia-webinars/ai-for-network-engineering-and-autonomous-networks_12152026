"""Check an intent file and say what's wrong in plain English."""

import sys
from pathlib import Path

from ibn import paths
from ibn.intent import IntentError, validate_text
from ibn.ui import console


def check_file(path: Path):
    """Validate any file under intent/. Returns the parsed object, or raises IntentError."""
    text = path.read_text(encoding="utf-8")
    if path.name == paths.GUARDRAILS_FILE.name:
        from ibn.guardrails import parse_guardrails

        return parse_guardrails(text)
    return validate_text(text)


def main(argv: list[str]) -> int:
    path = Path(argv[0]) if argv else paths.INTENT_FILE
    try:
        result = check_file(path)
    except (IntentError, FileNotFoundError) as exc:
        problems = exc.problems if isinstance(exc, IntentError) else [f"No file at {path}."]
        console.print(f"[bold red]{path.name} isn't valid:[/bold red]")
        for problem in problems:
            console.print(f"  - {problem}")
        return 1
    if hasattr(result, "site"):
        counts = (
            f"{len(result.reachability)} reachability, {len(result.isolation)} isolation, "
            f"{'1' if result.resilience else '0'} resilience, {'1' if result.capacity else '0'} capacity"
        )
        console.print(f"[bold green]{path.name} is valid.[/bold green] {result.site}: {counts}.")
    else:
        console.print(f"[bold green]{path.name} is valid.[/bold green]")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
