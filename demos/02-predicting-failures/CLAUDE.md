@AGENTS.md

## Claude Code

- The `optics` MCP server's tools, `uv run python -m optics.explain`, and `uv run pytest` run without asking. Every other command, and writing files, asks for approval first, which is intended.
- The `/maintenance-plan` skill, in `.claude/skills/maintenance-plan/`, writes a maintenance plan to `plans/maintenance-window.md`.
- Don't read the sample data generator, the database, or the tests. The MCP tools are the source of truth.
