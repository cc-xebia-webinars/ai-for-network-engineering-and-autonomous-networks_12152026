@AGENTS.md

## Claude Code

- The `aifabric` MCP server is declared in `.mcp.json`. Its tools run without asking.
- `uv run python -m aifabric.*` commands and `uv run pytest` run without asking.
- When asked to compare fabric designs, call the tools for each design and routing choice you compare, then show the numbers in a table.
