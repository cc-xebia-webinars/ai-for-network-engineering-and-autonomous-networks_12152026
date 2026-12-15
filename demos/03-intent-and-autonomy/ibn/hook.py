"""Claude Code PostToolUse hook: reject an invalid intent file the moment it's written.

It runs on every edit, whatever the model decides. Exit code 2 sends the message on stderr back
to Claude, which has to fix the file before it can carry on.
"""

import json
import sys
from pathlib import Path

from ibn import paths
from ibn.intent import IntentError
from ibn.validate import check_file


def check(payload: dict, intent_dir: Path | None = None) -> tuple[int, str]:
    """Return the exit code and the message for one hook payload."""
    intent_dir = (intent_dir or paths.INTENT_DIR).resolve()
    raw = (payload.get("tool_input") or {}).get("file_path")
    if not raw:
        return 0, ""
    file = Path(raw)
    if not file.is_absolute():
        file = Path(payload.get("cwd") or paths.PROJECT) / file
    file = file.resolve()
    if intent_dir not in file.parents or file.suffix not in (".yaml", ".yml"):
        return 0, ""
    try:
        check_file(file)
    except IntentError as exc:
        lines = "\n".join(f"- {p}" for p in exc.problems)
        return 2, (
            f"{file.name} isn't a valid intent file, so it can't stay as it is:\n{lines}\n"
            "Fix these problems and save the file again."
        )
    except FileNotFoundError:
        return 0, ""
    return 0, ""


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    code, message = check(payload)
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
