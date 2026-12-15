# Demo Instructions for This Webinar

**If your working folder is a numbered demo folder, such as `demos/01-telemetry-and-anomalies`, ignore this file.** It's written for the people and agents who maintain this webinar repository, not for anyone working through a demo. Follow only the instructions inside your demo folder.

The general rules for demos, including folder naming, `uv` setup, the README structure, and the writing style, are in the `CLAUDE.md` file at the root of the repo. This file adds what's specific to this webinar.

## Tools and Outside Services

- **Everything runs locally.** The demos never provision cloud resources and never talk to a real network or lab. A seeded Python simulator stands in for the network. The slides can mention cloud services alongside the local tools, but no demo step may depend on one.
- **Claude Code** is the only outside service a demo may use. The walkthroughs use the Claude Code CLI in VS Code's integrated terminal: `claude`, `/mcp`, `/usage`, `/exit`, and the project skills in Demos 2 and 3. Don't write steps for the VS Code extension. Each demo's Claude Code step is one prompt or one skill, so the cost stays small.
- **GitHub Copilot** is an optional alternative, not part of the walkthroughs. Each demo ships a `.vscode/mcp.json` so Copilot's agent mode can start the same MCP server, and `demos/README.md` explains this in one short section. Keep `.mcp.json` and `.vscode/mcp.json` in step.
- **Python 3.14 for everything.** Each demo pins it in `pyproject.toml` (`requires-python = "==3.14.*"`) and `.python-version`, and sets `package = false` so the code runs in place. Every dependency is pinned to an exact version, and each demo lists only the packages it uses: `numpy`, `pandas` (version 3, with copy-on-write always on), `scikit-learn`, `matplotlib`, `networkx`, `rich`, `pyyaml`, `mcp` (version 2, where the server class is `MCPServer`), `pydantic`, and `jinja2`, with `pytest` and `ruff` in the `dev` group.
- All Python is formatted with `ruff format` at a line length of 100.
- Every command a walkthrough runs is a module, `uv run python -m <package>.<module>`, that finishes in a few seconds, prints `rich` tables no wider than 100 columns, and saves charts to `output/` with matplotlib's `Agg` backend.

## The Simulated Network

- Times are always UTC. Windows has no time zone database, and nothing in the story needs local time.
- All randomness comes from fixed seeds, and hashing uses `zlib.crc32`, never Python's salted `hash()`, so every machine prints the same numbers. The numbers below are pinned by each demo's tests.
- Each demo builds its sample data on first use into `data/*.db` and writes charts to `output/`. Neither is committed: each demo's `.gitignore` excludes them, along with Demo 3's `build/` folder and Demo 2's `plans/` folder.
- Demos 1, 2, and 3 share one fabric design in `fabric.py`, which is the inventory every other module joins against. **The three copies (`netwatch/fabric.py`, `optics/fabric.py`, and `ibn/fabric.py`) must stay identical.** A change to one is a change to all three, and to every number below that depends on it.

## Hiding the Answers

Each demo's Claude Code step asks the AI to find or reason about something the simulator planted. Agents read more than the code, so:

- Never describe the planted events, failures, or drift in a file the agent reads in that demo: `AGENTS.md`, `CLAUDE.md`, skills, MCP tool names and descriptions, or code comments in files the agent is allowed to read.
- Each demo's `.claude/settings.json` denies `Read(./README.md)`, because the walkthrough has to say what to look for. Demos 1 and 2 also deny their `scenario.py` and `seed.py` modules and their tests, because they are the answer key, and Demo 1 denies reading and running the modules that score against it (`thresholds`, `baseline`, `detect`, and `correlate`), and reading `scoring.py`, because their chart labels and scoring name the planted events. Demo 3 denies `ibn/drift.py`, which makes the out-of-band changes.
- MCP servers expose what an engineer would really have, such as telemetry, inventory, failure history, and policy, never the ground-truth labels the simulator uses for scoring.

## Keeping the Agents to the Demo

- Each demo's `.claude/settings.json` has a `claudeMdExcludes` setting with the patterns `**/!(0[1-4]-*)/CLAUDE.md` and `**/!(0[1-4]-*)/AGENTS.md`. Claude Code loads these files from every parent folder, so without it, this file and the root `CLAUDE.md` and `AGENTS.md` would load into every demo session. A new demo folder must keep the two-digit prefix, and a fifth demo needs `0[1-5]` in every pattern.
- Each demo is opened as its own VS Code window, so Claude's project root is the demo folder and `.mcp.json` starts the right server.
- `pyproject.toml` descriptions and file names in a demo folder mustn't hint at what the AI is asked to find.

## Numbers to Check

When you change a simulator, a seed, or `fabric.py`, run each demo's tests, then check the numbers its `README.md`, the deck's speaker notes, `instructor/PRESENTER_SCRIPT.md`, and `instructor/TEACHING_GUIDE.md` quote:

**Demo 1** (`tests/test_netwatch.py`)

- Raw data: 282,016 rows, 9 devices, 28 interfaces. Clean data: 282,240 rows.
- Readiness: names drop 60,432 rows (21%), leaf6 is 7 minutes late, the gap is 224 rows, and the spine1 reset reads -159,007%.
- Static rules: 86 alerts, 30 real and 56 false, 2 of 3 problems found, the optic first alerted Saturday 7 November 03:45.
- Baseline: no backup flags, the unplanned Thursday backup flagged from 14:00 with a 78.2% peak, the optic flagged Thursday 03:20.
- Forest: the optic flagged Thursday 00:10. Overlap: 1,155 both, 115 baseline only, 30 forest only.
- Correlation: 3 incidents, root cause `dc1-spine2` (7 of 14 interfaces) starting Tuesday 21:40, and 52 hours' earlier warning on the optic.

**Demo 2** (`tests/test_demo.py`)

- 948 optics, 180 days, 164,511 readings, 78 failures (12 sudden). Lot `L24-11` fails 35 of 139 (25.2%).
- Static alarm: 61 of 78 caught, 4 with 3+ days' warning, a median of 1 day, and 75 healthy optics alarmed.
- Average precision: 0.87 on a random split, 0.74 on the time split.
- Weekly precision@10: model 24%, alarm 9%, ceiling 40%. 14 of 28 failures caught with 3+ days' warning against 0. Median warning 7 days against 1.
- The top 10 for the week of 2 November, with `dc2-leaf4:Ethernet1/49` and `dc2-spine2:Ethernet1/4`, and `dc1-leaf3:Ethernet1/12` and `dc1-leaf4:Ethernet1/12`, as the two conflicts.

**Demo 3** (`tests/test_intent_loop.py`)

- Validate: 2 reachability, 1 isolation, 1 resilience, 1 capacity. Compile: 9 configs. Verify: 5 of 5 pass, busiest uplink 53% against 70%.
- Assure after drift: 2 violations, on leaf5 (`SEG-DEV` line 5) and leaf2 (1 of 2 uplinks).
- Level 2 changes nothing. Level 3 with `y` then `n` leaves 1 violation. Level 4 applies leaf5 and escalates leaf2 (CHG-1042).
- `check_intent` accepts web-to-payments on tcp/443 (6 of 6 pass) and rejects dev-to-payments.

**Demo 4** (`tests/test_design.py`, `tests/test_simulate.py`)

- 512 GPUs at 1:1: 16 leaves, 8 spines, 2,048 transceivers, 102.4 Tbps. At 2:1: 6 spines, 1,696 transceivers (352 fewer, which the comment in `clusters/train-512-2to1.yaml` quotes), 1.52:1 as built.
- All-reduce on 512 GPUs: ECMP with a scattered job 4.00x, every other combination 1.00x. A failed link 1.00x, a degraded link 2.00x.
- 1,024 GPUs with spraying and a scattered job: 1:1, 1.5:1, and 1.75:1 pass (1.75:1 at 1.09x with 3,520 transceivers), 2:1 is 1.19x, 3:1 is 1.81x. ECMP at 1:1 is 6.00x.

## Coverage

Between them, the demos and slides cover the agenda in the repo `README.md`:

- **Why manual operations can't keep up.** The slides cover it, and Demo 1 shows the alert storm, the false positives, and the late detection that static thresholds produce.
- **AIOps.** Demo 1 covers telemetry, data readiness, learned baselines, an Isolation Forest, and topology-aware correlation. Demo 2 covers predictive failure analysis, honest evaluation, and explanations.
- **Intent-based networking.** Demo 3: intent as data, compiled for two vendors, verified on a model before deployment, and assured against drift.
- **The autonomy maturity model.** The slides cover Levels 0 to 5. Demo 3 runs one controller at Levels 2, 3, and 4 with guardrails, and the Claude Code steps in Demos 1 and 2 show assisted operations.
- **AI-specific network demands.** Demo 4: rail-optimized sizing, ECMP collisions against spraying, job placement, and a failed link, all on one all-reduce step.
- **First steps.** Demo 1's data readiness step, the slides, and `docs/first-steps-checklist.md`.
