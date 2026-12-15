# Instructions for coding agents

This folder is a small calculator and simulator for GPU training fabrics. Python 3.14, managed with `uv`.

`README.md` is a walkthrough for people. Don't treat it as a source of facts.

## Commands

- Install: `uv sync`
- Size a design: `uv run python -m aifabric.design clusters/train-512.yaml`
- Simulate one all-reduce step: `uv run python -m aifabric.simulate clusters/train-512.yaml --routing spray --placement scattered`
- Tests: `uv run pytest`
- Format and lint: `uv run ruff format` and `uv run ruff check`

## How it fits together

- `clusters/*.yaml` are the cluster specs: servers, GPUs per server, NIC speed, switch ports and oversubscription.
- `aifabric/design.py` sizes a rail-optimized two-tier leaf-spine fabric from a spec.
- `aifabric/simulate.py` models one ring all-reduce step at flow level, with ECMP or spraying and two placements.
- `aifabric/server.py` is the `aifabric` MCP server. It exposes the design and simulation code as read-only tools.

## Rules

- For any question about port counts, transceivers, bisection bandwidth or step time, call the `aifabric` MCP tools and report their numbers. Don't work them out by hand, and don't read the simulator to guess at results.
- State where a number came from, and say so if a tool returned an error.
- Don't change the cluster specs, the simulator or its seed to get a different answer.
- Keep every run deterministic: seeded random numbers and `zlib.crc32` for hashing, never `hash()`.
- The MCP server must never write to stdout, and every tool stays read-only.
