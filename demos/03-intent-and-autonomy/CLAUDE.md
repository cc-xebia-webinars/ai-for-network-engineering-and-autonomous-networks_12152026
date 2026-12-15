@AGENTS.md

## Claude Code

- `ibn.validate` and `ibn.verify` run without asking. Everything else asks first.
- The `ibn` MCP server is read-only. Use `check_intent` to test a candidate file before you edit.
- The `/intent-author` skill drafts an intent change from plain English.
- A hook validates every edit under `intent/`. If it reports a problem, fix the file before you do anything else.
