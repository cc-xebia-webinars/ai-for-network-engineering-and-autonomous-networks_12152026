"""Where the demo reads and writes. Tests point these at a temporary folder."""

from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
INTENT_DIR = PROJECT / "intent"
INTENT_FILE = INTENT_DIR / "fabric-intent.yaml"
GUARDRAILS_FILE = INTENT_DIR / "guardrails.yaml"
TEMPLATES = PROJECT / "templates"
BUILD_DIR = PROJECT / "build" / "configs"
DB_PATH = PROJECT / "data" / "network.db"
AUDIT_PATH = PROJECT / "data" / "audit.jsonl"
