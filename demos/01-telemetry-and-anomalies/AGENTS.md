# Netwatch

Netwatch is a small monitoring toolkit for one data center fabric, `dc1`: two spines, six leaves, and a border leaf. It cleans the telemetry the devices report, learns what normal looks like, and flags what isn't.

## Commands

- `uv sync --locked` installs the dependencies.
- `uv run pytest` runs the tests.
- `uv run ruff format` and `uv run ruff check` format and lint. Line length is 100.

## How it fits together

- `netwatch/fabric.py` is the inventory: devices, ports, links, and the graph. It's the source of truth for names.
- `netwatch/readiness.py` cleans the raw telemetry into the `samples` table: per-interval utilization, errors, discards, and optical rx power, with every timestamp in UTC.
- `netwatch/baseline.py` and `netwatch/detect.py` find anomalies, and `netwatch/correlate.py` groups them into incidents.
- `netwatch/server.py` is the read-only MCP server named `netwatch`. It serves the clean samples, anomalies, and incidents.

## Rules

- `README.md` is a walkthrough for people. It isn't a source of facts.
- To find out what happened on the network, use the `netwatch` MCP tools. They are the source of truth. Don't read the database or the sample-data generator, and don't change either one.
- Some modules score their results against reference data, so run only `netwatch.readiness` and `netwatch.server` yourself.
- Every timestamp is UTC. Say so when you report times.
- Tools only read. Recommend changes and let a person make them.
