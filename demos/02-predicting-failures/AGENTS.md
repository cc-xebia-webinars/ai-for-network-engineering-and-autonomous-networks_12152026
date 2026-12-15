# Instructions for coding agents

This folder is a small sample project about optic health in a three-site data center fabric. It has simulated telemetry for 948 optics, a model that ranks them by risk of failing, and a read-only MCP server.

`README.md` is a walkthrough for people. It isn't a source of facts, so don't use it as one. Use the `optics` MCP server's tools as the source of truth: the risk ranking, an optic's recent readings, the effect of swapping a set of optics, and the maintenance policy.

## Commands

- `uv sync --locked` installs the dependencies.
- `uv run python -m optics.seed --reset` rebuilds the sample data in `data/optics.db`.
- `uv run python -m optics.explore`, `optics.rule`, `optics.train`, and `optics.explain` produce the analysis. `optics.explain` writes the ranking the server reads.
- `uv run python -m optics.server` starts the MCP server over stdio.
- `uv run pytest`, `uv run ruff format`, and `uv run ruff check` test and format the code.

## How it fits together

- `optics/fabric.py` is the inventory of devices, links, and server ports. It's identical in three demos, so don't change it.
- `optics/data.py` and `optics/features.py` turn the readings into features, and `optics/train.py` and `optics/explain.py` build and use the model.
- All times are UTC.

## Rules

- Don't read or change the database or the files that generate the sample data, and don't change the sample data.
- Don't invent readings, scores, or topology. If a tool doesn't return something, say so.
- Plans and proposals are for a person to approve. Don't schedule or change anything.
