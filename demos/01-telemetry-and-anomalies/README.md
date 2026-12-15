# Demo 1: Telemetry, Data Readiness, and Anomaly Detection

In this demo you'll work with five weeks of telemetry from one data center fabric. You'll start by cleaning up the raw data that every AI tool depends on, then see how static thresholds bury a team in alerts and still miss real problems, and then learn what "normal" looks like for each interface. An Isolation Forest and a topology-aware correlation step bring dozens of alerts down to a handful of incidents. At the end you'll connect Claude Code to the same telemetry through a read-only MCP server and ask it what went wrong. MCP, the Model Context Protocol, is an open standard that lets an AI assistant such as Claude Code call tools you write. Here the tools are Python functions in `netwatch/server.py`, and all they can do is read.

## Before You Start

You'll need these installed:

- [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.11 or later
- [Visual Studio Code](https://code.visualstudio.com/)
- The [Claude Code CLI](https://code.claude.com/docs/en/setup), signed in with a Claude Pro, Max, Ultra, Team, or Enterprise plan or a Claude Console account

Open this folder as its own VS Code window, and trust it if VS Code asks. Open a terminal in VS Code (**Terminal** > **New Terminal**) and install the dependencies:

```
uv sync
```

Next, build the sample data. It takes a few seconds, and every other command builds it for you if it's missing:

```
uv run python -m netwatch.seed
```

The data covers the `dc1` fabric: two spines, six leaves, and a border leaf, with 28 monitored interfaces (both ends of 14 links). There are four weeks of history, from Monday 5 October to Sunday 1 November 2026, and an evaluation week from Monday 2 to Sunday 8 November. Every timestamp is UTC. To start over at any time, run `uv run python -m netwatch.seed --reset`.

## What's in This Folder

| File | Purpose |
|------|---------|
| `netwatch/fabric.py` | The inventory: devices, ports, links, and the graph |
| `netwatch/data.py` | Shared helpers: loading the clean samples, name normalization, and time handling |
| `netwatch/seed.py` | Builds the raw telemetry database in `data/` |
| `netwatch/readiness.py` | Finds the problems in the raw data and writes the clean `samples` table |
| `netwatch/thresholds.py` | Static alert rules, scored against the answer key |
| `netwatch/baseline.py` | Learned hour-of-week baselines, and the first chart |
| `netwatch/scoring.py` | Compares detections with the answer key, the simulator's list of planted problems |
| `netwatch/detect.py` | An Isolation Forest over several metrics at once |
| `netwatch/correlate.py` | Groups anomalies into incidents, and draws the second chart |
| `netwatch/server.py` | The read-only MCP server named `netwatch` |
| `.mcp.json` | Tells Claude Code how to start the server |
| `.vscode/mcp.json` | The same server definition for GitHub Copilot in VS Code |
| `AGENTS.md`, `CLAUDE.md` | Instructions for coding agents working in this folder |
| `.claude/settings.json` | Shared Claude Code permissions |
| `tests/` | 19 tests that pin the numbers in this walkthrough |

## Where the Demo Is Going

Steps 1 to 3 get the data ready, and the steps after that move through three stages, each building on the one before.

| Step | Technique | Stage |
|------|-----------|-------|
| 4 | Fixed thresholds that never change | Static rules |
| 5 | A statistical baseline learned from history | Learning from the data |
| 6 | Machine learning with an Isolation Forest | Learning from the data |
| 7 | Correlation by time and topology, with nothing trained | Learning from the data |
| 8 and 9 | Claude Code explaining the results through the MCP server | LLMs |

Step 5 learns from history without machine learning, and step 7 groups anomalies with rules rather than a trained model. In steps 8 and 9, Claude Code builds on the earlier steps by explaining what they found.

## Presentation Trail

### Part 1: The raw data

#### Step 1: Read the inventory

Open `netwatch/fabric.py` and look at `devices()` and `links()`. The file also describes other sites that later demos use, so you can skip those. Together, the two functions list everything that's supposed to exist: two spines, six leaves in three pairs, and a border leaf. Each leaf has one 100G uplink to each spine. Leaves 5 and 6 come from a second vendor, whose ports look like `et-0/0/48` instead of `Ethernet1/49`. Every later step joins telemetry to this inventory, so these are the names everything else has to match.

```mermaid
flowchart TB
    subgraph spines["Spines"]
        spine1["dc1-spine1"]
        spine2["dc1-spine2"]
    end

    %% The pairs are declared last to first because some Mermaid versions lay them out right to left.
    subgraph pair3["Leaf pair, second vendor"]
        leaf5["dc1-leaf5"]
        leaf6["dc1-leaf6"]
    end
    subgraph pair2["Leaf pair"]
        leaf3["dc1-leaf3"]
        leaf4["dc1-leaf4"]
    end
    subgraph pair1["Leaf pair"]
        leaf1["dc1-leaf1"]
        leaf2["dc1-leaf2"]
    end
    border1["dc1-border1"]
    outside(["Outside world"])

    spines ---|2 uplinks| leaf1
    spines ---|2 uplinks| leaf2
    spines ---|2 uplinks| leaf3
    spines ---|2 uplinks| leaf4
    spines ---|2 uplinks| leaf5
    spines ---|2 uplinks| leaf6
    spines ---|2 uplinks| border1
    border1 --- outside
```

| In the diagram | What it is |
|----------------|------------|
| Spine | A core switch that connects the leaves to one another. Every leaf links to both spines, so traffic from one leaf to another crosses a single spine. Spines don't connect to servers or to each other. |
| Leaf | A switch that servers plug into. Its links to the spines are called uplinks. With one uplink to each spine, a leaf keeps forwarding traffic if one uplink goes down. |
| Leaf pair | Two leaves that share the same servers, so a server stays connected if one of its links goes down. This demo doesn't monitor the server links, so the diagram leaves the servers out. |
| Second vendor | Leaves 5 and 6 come from a different vendor, which names its ports differently. Step 3 shows why that matters. |
| Border leaf | A leaf that connects the fabric to networks outside the data center, rather than to servers. Like the other leaves, it links to both spines. |
| Outside world | Anything beyond the data center, such as the internet or a company's wide area network. This demo doesn't model anything past the border leaf. |
| Line | A link between two devices. A line to the spines box stands for 2 uplinks, one to each spine. This demo monitors both ends of those 14 uplinks, which makes 28 interfaces. |

#### Step 2: Look at the raw telemetry

The seed command you ran earlier built `data/telemetry.db`. Run it again and it reports what's in the database:

```
uv run python -m netwatch.seed
```

You'll see 9 devices, 28 interfaces, and 282,016 rows from `2026-10-05` onward. The table holds what a collector really stores: cumulative counters, which only count upward, for octets (bytes), errors, and discards, plus a gauge, which is a reading of the moment, for optical receive power in dBm (a logarithmic power measure where a lower number means a weaker signal). Five weeks of 5-minute samples for 28 interfaces would be 282,240 rows, so some rows are already missing. The last sample also says `00:02` on 9 November, two minutes into a day that shouldn't have any data yet, and the next step explains why.

#### Step 3: Fix the data before anything else

Open `netwatch/readiness.py`. It checks the raw table against the inventory and the clock, then writes a clean `samples` table with per-interval rates. Run it:

```
uv run python -m netwatch.readiness
```

The report lists four problems.

- **Interface names:** `leaf5` and `leaf6` add a unit suffix (`et-0/0/48.0`), and `leaf2` comes from an older poller that says `Eth1/49`. A plain join to the inventory would silently drop 60,432 rows, which is 21% of the data, so the code normalizes the names first.
- **Clock skew:** `leaf6` stamps its samples off the 5-minute grid, which tells you the clock is wrong but not by how much. To find out, the code compares `leaf6`'s traffic with what the spines saw on the same links and looks for the shift that lines them up. That comes out to 7 minutes late, with a correlation of 1.00. It also accounts for the odd `00:02` from step 2, since `leaf6`'s last sample was taken at 23:55 and stamped 7 minutes later.
- **Collection gap:** the collector was down for 40 minutes on Wednesday 4 November, so 224 rows don't exist. They're left empty rather than interpolated, because a model can't tell an invented number from a real one.
- **Counter reset:** `dc1-spine1` rebooted on Sunday 1 November and its counters restarted near zero. A naive delta reads about -159,007% utilization for those seven interface intervals.

Every later step reads this table. A baseline built on the raw data would learn the wrong normal, and a detector would flag the wrong things.

### Part 2: From thresholds to AIOps

In this demo, AIOps means the statistical and machine learning techniques in steps 5 to 7, and the LLM work comes in Part 3.

#### Step 4: Try static thresholds

This step begins the first stage, static rules.

Open `netwatch/thresholds.py`. The rules are ones many teams still run: utilization above 80% of link speed, more than 50 errors or 100 discards in 5 minutes, and receive power below -10 dBm. An alert is one interface breaching one rule, and it stays open until the rule has been quiet for an hour. Run it:

```
uv run python -m netwatch.thresholds
```

The evaluation week produces 86 alerts. The program scores them against the answer key, which is the list of problems the simulator planted and ships with the sample data so every method can be scored the same way. There are three: a line card on `dc1-spine2` that fails on Tuesday evening, an optic that weakens slowly over several days (the slow-burn optic), and an unplanned backup on Thursday afternoon. Of the 86 alerts, 30 belong to real problems and 56 are false positives:

- All 56 false positives come from the nightly backups, which push four uplinks and their spine ports past 80% every night from 01:00 to 02:30.
- 28 of the 30 real alerts arrive at once on Tuesday evening, when the spine card fails. That's one error alert and one discard alert on each of its 14 interfaces, which is what an alert storm looks like.
- The other 2 real alerts belong to the slow-burn optic, and the first of them doesn't fire until Saturday 7 November at 03:45, after days of decline.
- The unplanned Thursday backup never alerts at all, because it runs near 75%, under the rule.

#### Step 5: Learn what normal looks like

This step begins the second stage, learning from the data.

Open `netwatch/baseline.py` and read `learn()` and `score()`. For each interface and each hour of the week, `learn()` takes the median of the four history weeks and the median absolute deviation (MAD), which is the median distance of readings from that median. It's a measure of spread that a few odd readings can't distort. In `score()`, a reading counts as unusual when it's more than 5 of those deviations from the median for three samples in a row. Run it:

```
uv run python -m netwatch.baseline
```

No utilization flags fall inside the nightly backup windows, because backups are part of normal at 01:00. The unplanned Thursday backup is flagged from 14:00 on four interfaces (72 samples), even though its peak across those four is only 78.2%, and the slow-burn optic is first flagged on Thursday 5 November at 03:20, about 48 hours before the static rule.

Open `output/baseline-vs-threshold.png` to see one of those uplinks, `dc1-leaf3 Ethernet1/49`, across the week. Its Thursday peak is a little lower, at 77.6%. The backups sit inside the band, and the unplanned Thursday backup sticks out above it while staying under the red 80% line. The band spikes off the top of the chart around each backup window because the 02:00 hour is half backup and half quiet in the history, so its normal range is wide. The 01:00 hour is all backup, so its band is narrow around 85%, and the white areas beside it are values the band doesn't cover.

#### Step 6: Look at several metrics together

Open `netwatch/detect.py` and read `features()` and `score()`. An Isolation Forest is trained only on the four history weeks, using four features for each sample: utilization, errors, and discards, each compared with what's normal for that interface at that hour (the baseline from step 5), and receive power compared with the interface's own median. The forest flags points that are easy to separate from everything it saw before. An unusual point can be cut off from the rest with only a few random splits, while a typical point takes many. Run it:

```
uv run python -m netwatch.detect
```

The table shows when each approach first noticed each real problem. The forest flags the slow-burn optic on Thursday 5 November at 00:10, about 3 hours before the baseline and 52 hours before the static rules, because a small drop in power together with new errors is unusual even though neither is large on its own. It flags the other two problems as well.

The lines under the table show how much the two detectors overlap. They agree on 1,155 samples, the baseline flags 115 on its own, and the forest flags 30 on its own, so each one catches some things the other misses.

#### Step 7: Turn anomalies into incidents

Open `netwatch/correlate.py` and read `anomaly_runs()` and `build_incidents()`. The first merges the anomalies from steps 5 and 6 into runs on each interface. The second puts runs that start within 20 minutes of each other on connected devices (the same device, a direct link, or a shared neighbor in `fabric.graph`) into one incident, and the device that appears most often becomes the probable root cause. Run it:

```
uv run python -m netwatch.correlate
```

You get three incidents:

- INC-1 starts on Tuesday 3 November at 21:40, with errors and discards on 14 interfaces, 7 of them on `dc1-spine2`.
- INC-2 is the weakening optic on `dc1-leaf4 Ethernet1/49`, starting Thursday at 00:10.
- INC-3 is the unplanned Thursday backup, which shows up as unusual traffic around `dc1-leaf3` that afternoon.

The side-by-side table at the end compares the two approaches. Someone working from the static alerts has 86 of them to read, against 3 incidents. The static rules found 2 of the 3 real problems where correlation found all 3, with 56 false positives against none, and correlation noticed the slow-burn optic 52 hours earlier.

Open `output/incident-timeline.png` to see it. The top panel shows the static alerts and the bottom panel shows the three incidents as gray bars. INC-2 runs to the right edge because it's still open when the data ends.

### Part 3: An AI assistant on your telemetry

#### Step 8: Read the MCP server

This step begins the third stage, LLMs, in which Claude Code works from the output of steps 5 to 7 through the `anomalies` and `incidents` tools.

Open `netwatch/server.py`. This is the small MCP server described in the introduction, with five tools: `list_devices`, `topology`, `interface_metrics`, `anomalies`, and `incidents`. Every tool is marked read-only, so nothing an assistant does can change the data. Long time ranges come back hourly and short ones every 5 minutes, which keeps the results small. Interface names can be written short or long, because the server uses the same normalization you saw in step 3. It also serves the clean data, so Claude benefits from the same data readiness work you just did. Then open `.mcp.json`, which tells Claude Code to start the server with `uv run python -m netwatch.server`.

#### Step 9: Ask Claude what happened

Before you start, note that `.claude/settings.json` stops Claude from reading this README, the sample-data generator (`scenario.py` and `seed.py`), the tests, and the five modules that hold or score against the answer key (`thresholds.py`, `baseline.py`, `detect.py`, `correlate.py`, and `scoring.py`). It also stops Claude from running the four scoring commands. Claude has to work from the MCP tools the way an engineer would, so if it's refused access to any of those, that's expected.

Start Claude Code:

```
claude
```

The first time Claude Code starts in a folder, it asks whether you trust the files in it, so choose to trust the folder. It then reports a new MCP server in `.mcp.json`, and you should choose the option to use it. Then check that the server is connected:

```text
/mcp
```

`netwatch` should be listed as connected, with its five tools. If it shows as failed, make sure `uv sync` ran in this folder, then `/exit` and start `claude` again. Press **Esc** to close the list and send this prompt:

```text
Something went wrong on the dc1 fabric on Tuesday night, 3 November. Use the netwatch tools to work out what happened, which device is the most likely root cause, and what evidence supports that. Then tell me if anything else this week needs attention.
```

Claude can only read here. It calls the tools, looks at the metrics, and explains what it finds, but it can't change anything on the network, so it advises and a person decides. On the six-level autonomy scale that runs from Level 0 (fully manual) to Level 5 (fully autonomous), that's Level 1 to 2, where the system informs and recommends and people take the action. Claude's wording will vary from run to run, but the facts it reports should match the telemetry. A good answer does these things:

- Names `dc1-spine2` as the most likely root cause, around 21:40 to 22:20 UTC.
- Backs that up with errors and discards on every spine2-facing link at the same time, and on spine2's own ports.
- Flags `dc1-leaf4 Ethernet1/49` as needing attention, with receive power falling from about -2.5 dBm and errors rising, well before a static rule would trip.
- May also mention Thursday afternoon's unusual traffic on the `dc1-leaf3` uplinks, which stayed below 80% but was far above normal for that time.

Exit when you're done:

```text
/exit
```

## What You Saw

- The data had to be fixed before anything else. Mismatched port names, a skewed clock, a collection gap, and a counter reset would each have corrupted a baseline or a model, and the clock skew was measured by comparing against a neighbor.
- Static thresholds produced 86 alerts: 56 false positives from normal nightly backups, an alert storm from one failing spine, one real problem (the unplanned Thursday backup) missed entirely, and another noticed days late.
- Learned baselines and an Isolation Forest treated the nightly backups as normal, caught the unplanned Thursday backup that stayed under every threshold, and flagged the slow-burn optic about 52 hours earlier.
- Correlating anomalies with the topology reduced the alerts to 3 incidents with a named probable root cause.
- Claude Code investigated through a read-only MCP server on the same clean data. That's assisted operations, where it advises and a person decides.
