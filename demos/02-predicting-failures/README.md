# Demo 2: Predicting Optic Failures

In this demo you'll predict which optics in a three-site fabric are about to fail, using six daily telemetry signals for each of 948 optics. You'll see why the usual static alarm fires too late, build features from the signals that come before a failure, and score a model two ways, the easy way and the honest way. Then Claude Code turns the ranking into a maintenance plan that respects the fabric's redundancy and your change policy. Claude proposes the plan and a person approves it.

## Before You Start

You'll need these installed:

- [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.11 or later
- [Visual Studio Code](https://code.visualstudio.com/)
- The [Claude Code CLI](https://code.claude.com/docs/en/setup), signed in with a Claude Pro, Max, Ultra, Team, or Enterprise plan or a Claude Console account

Open this folder as its own VS Code window, trust it if VS Code asks, and open a terminal (**Terminal** > **New Terminal**). Install the dependencies:

```
uv sync
```

The first command that needs sample data builds it automatically, so there's nothing else to set up. You'll build it yourself in Step 2.

## What's in This Folder

| File | Purpose |
|------|---------|
| `optics/fabric.py` | The fabric inventory: three sites, each with spines, six leaves, and a border leaf |
| `optics/seed.py` | Builds `data/optics.db`: 948 optics, 180 days of readings, and the failures that happened |
| `optics/explore.py` | Draws the chart of failing and healthy optics and prints failure rates by model and lot |
| `optics/rule.py` | The static alarm, and how well it does |
| `optics/features.py` | Turns daily readings into features and labels |
| `optics/train.py` | Trains the model and evaluates it with a random split and a time split |
| `optics/explain.py` | Shows what the model relies on and ranks the fleet for the week of 2 November |
| `optics/server.py` | A read-only MCP server named `optics`: ranking, history, drain impact, and policy (see Step 8) |
| `docs/maintenance-policy.md` | The change policy, written by people |
| `.claude/skills/maintenance-plan/` | The skill that writes the maintenance plan |
| `tests/` | The tests that pin the numbers in this walkthrough |

## Presentation Trail

### Part 1: The signals and the static alarm

#### Step 1: Meet the fleet

Open `optics/fabric.py`. It's the same inventory you saw in Demo 1: every site has two spines, six leaves, and a border leaf, and every server connects to two leaves. An optic sits at each end of a link, and this demo watches the leaf end of every server port (25G) and both ends of every fabric link (100G). That comes to 316 optics per site and 948 in all. An optic's id is its device and port, such as `dc2-leaf4:Ethernet1/49`.

```mermaid
flowchart TB
    subgraph spines["Spines"]
        spine1["dc1-spine1"]
        spine2["dc1-spine2"]
    end

    %% The pairs are declared last to first because some Mermaid versions lay them out right to left.
    subgraph pair3["Leaf pair"]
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

    web["dc1-web-01"]
    app["dc1-app-01"]
    pay["dc1-pay-01"]
    outside(["Outside world"])

    spines ---|2 uplinks| leaf1
    spines ---|2 uplinks| leaf2
    spines ---|2 uplinks| leaf3
    spines ---|2 uplinks| leaf4
    spines ---|2 uplinks| leaf5
    spines ---|2 uplinks| leaf6
    spines ---|2 uplinks| border1
    leaf1 & leaf2 --- web
    leaf3 & leaf4 --- app
    leaf5 & leaf6 --- pay
    border1 --- outside
```

| In the diagram | What it is |
|----------------|------------|
| Spine | A core switch that connects the leaves to one another. Every leaf links to both spines, so traffic from one leaf to another crosses a single spine. Spines don't connect to servers or to each other. |
| Leaf | A switch that servers plug into. Its links to the spines are called uplinks. With one uplink to each spine, a leaf keeps forwarding traffic if one uplink goes down. |
| Leaf pair | Two leaves that share the same servers. Each server has one link to each leaf in its pair, so it stays connected if one of those links goes down. |
| Border leaf | A leaf that connects the fabric to networks outside the data center, rather than to servers. Like the other leaves, it links to both spines. |
| Server | A machine that runs applications. Each leaf pair hosts 48 servers, and the diagram shows one from each pair: `dc1-web-01`, `dc1-app-01`, and `dc1-pay-01`. |
| Outside world | Anything beyond the data center, such as the internet or a company's wide area network. This demo doesn't model anything past the border leaf. |
| Line | A link between two devices. A line to the spines box stands for 2 uplinks, one to each spine. There's an optic at each end of every link, a small pluggable module that turns electrical signals into light for the fiber cable and back again. |

The `dc2` and `dc3` sites are identical, with `dc2` or `dc3` in place of `dc1` in each name.

#### Step 2: Build the data

Build the sample data:

```
uv run python -m optics.seed --reset
```

The summary shows 948 optics, 180 days from 6 May to 1 November 2026, and about 164,500 readings. Each reading has received and transmitted power, laser bias, temperature, and counts of corrected and uncorrected forward error correction (FEC) errors. There are 78 failures. A failed optic is replaced and its readings stop, which keeps the data easy to work with.

Failures are far more frequent here than in a real fabric, so the model has enough examples to learn from. Look at the failure rate by model, where `25G-SR-b` fails 11.9% of the time against 4.8% for `25G-SR-a`. Keep that gap in mind, because Step 3 explains it.

#### Step 3: See what precedes a failure

Open `optics/explore.py`. For each of three degradation patterns it picks one failing optic and compares it with a healthy optic of the same model.

```
uv run python -m optics.explore
```

Open `output/failing-vs-healthy.png` in VS Code. Each column is one pattern and each row is one signal, over the 30 days before the failure.

- A dirty or damaged connector shows up as received power that decays, slowly at first and then quickly.
- An aging laser shows up as bias current and temperature climbing together.
- Error correction running out shows up as corrected FEC errors growing by orders of magnitude. FEC lets the link repair bit errors on its own, so a rising count of corrected errors means the link is working harder and harder to avoid lost frames.

The FEC panels use a log scale, where each step up the axis is ten times the one below it, so a line that climbs steadily is growing by orders of magnitude. Compare the trends rather than the absolute levels, since the failing and healthy optics start from different baselines. The legend is at the bottom of the figure.

The table printed in the terminal explains the gap from Step 2. Lot `L24-11` of `25G-SR-b` failed 35 times out of 139 optics (25.2%), while every other lot sits between 3.6% and 8.8%. That makes model and lot worth keeping as features.

#### Step 4: Score the static alarm

Open `optics/rule.py`. This is the alarm most monitoring tools already have, which fires on received power below the model's low-warning threshold or on any uncorrected FEC error.

```
uv run python -m optics.rule
```

Of 78 failures, the alarm fired before 61 (78%), but only 4 of those gave three or more days of warning and the median warning was 1 day. By the time it fires, frames are already being lost. It also raised alarms on 75 optics that never failed, and 20 of those alarmed on 10 or more days. These are healthy optics on long fiber runs that sit just above the threshold and cross it with ordinary noise.

### Part 2: A model, scored honestly

#### Step 5: Read the features

Open `optics/features.py`. Each feature matches a physical way an optic fails, and the comments say which.

For the connector pattern:

- Received power slopes over 7 and 14 days.
- The drop in received power over 14 days.
- The margin to the alarm threshold.

For the laser pattern:

- Bias drift against the optic's own median from a week earlier.
- Temperature against the optic's own normal.
- Comparing each optic with its own history removes the differences between one optic and another.

For error correction, and for context:

- The trend in corrected FEC errors, measured in logs so a rise of 3x looks the same on a quiet optic and a busy one.
- Whether uncorrected errors appeared in the last 7 days.
- Model, lot, and age.

The label is "fails within the next 14 days". Every feature for a day uses only readings up to that day, so the model never sees the future.

#### Step 6: Score it twice

Open `optics/train.py`. It trains a gradient boosting classifier, which builds many small decision trees, each one correcting the mistakes of the one before. A weight on the rare failing days keeps the model from ignoring them. Then it scores the model two ways.

```
uv run python -m optics.train
```

Average precision is a score from 0 to 1 for how well the real failures rise to the top of a ranked list. A score of 1.0 means every failing day is ranked above every healthy one, and a random guess scores the failure rate, which is 0.01 here.

- The random split gives 0.87, which is too good to trust. Days from the same optic land on both sides of the split, so the model has already seen the days next to the ones it's tested on.
- The time split trains on the first 120 days and tests on the last 60, which matches how the model will be used. It scores 0.74, a solid result but a more realistic one.

Accuracy is the wrong measure here, because answering "healthy" for every optic is 99% accurate. The last table uses measures an operations team cares about. Each Sunday, rank the fleet by risk and take the top 10, since a team can replace about 10 optics in the week that starts on Monday. **Precision@10** is the share of those 10 that really fail within the next 14 days. For the alarm, the list is its 10 most severe alarms, which is its best case. Over the seven weekly lists in the test period:

| Measure | Static alarm | Risk model | Perfect list |
|---------|-------------:|-----------:|-------------:|
| Weekly precision@10 | 9% | 24% | 40% |
| Failures caught with 3+ days' warning (of 28) | 0 (0%) | 14 (50%) | 27 (96%) |
| Median warning | 1 day | 7 days | 9 days |

Only 28 failures fall inside the seven 14-day windows (7 September to 1 November), and most of the 78 failures in the data happened before the test period. That's about 4 new failures per weekly list, so even a perfect list of 10 tops out at 40%, which is the last column. Against that ceiling, the model's 24% is better than it first looks.

#### Step 7: Explain and rank

Open `optics/explain.py`. It shows which features the model relies on using permutation importance, which shuffles one feature at a time and measures how much the score drops. Then it trains on every day it can label and scores each optic on Sunday 1 November, for the week starting Monday 2 November.

```
uv run python -m optics.explain
```

The first table lists each feature with its drop in score. A bigger drop means the model leaned on that feature more, and here it relies mostly on the FEC trend (0.392) and the bias drift (0.215), with everything else well behind. Each of the top 10 comes with up to three reasons, such as "rx down 3.5 dB in 14 days" or "bias 15% above its own normal". The reasons come straight from the readings, so an engineer can check every one of them. The top 20 are saved in `output/replace-this-week.csv` and in a `risk_ranking` table.

### Part 3: From a ranking to a plan

#### Step 8: Read the server and the policy

Open `optics/server.py`. MCP, the Model Context Protocol, is an open standard that lets an AI assistant such as Claude Code call tools you write. Here the tools are Python functions in this file, and they can only read. The server has four:

- `risk_ranking` returns the table from Step 7, and tells you to run `optics.explain` if it's missing.
- `optic_history` returns an optic's recent daily readings.
- `drain_impact` uses the fabric topology to say what goes down when optics are swapped, and whether a set of them together breaks redundancy.
- `maintenance_policy` returns the text of `docs/maintenance-policy.md`.

Next, open `docs/maintenance-policy.md`. It sets out three windows in the week of 2 November (Tuesday, Wednesday, and Thursday, 22:00 to 02:00 UTC) and allows at most 4 swaps per window. Two optics mustn't share a window if together they'd take down both uplinks of a leaf or both links of a server, the payments leaves (`leaf5` and `leaf6`) are swapped only on Tuesday, and every swap needs a rollback step.

Several things keep the tools safe. Each one is marked read-only, the database is opened in read-only mode, and no tool writes a file or sends anything to a device. `drain_impact` uses `optics/fabric.py` to map each optic to its link or server port, so it can tell which optics sit on the two uplinks of one leaf, or on the two links of one server, without guessing.

Through these tools Claude can read the ranking, the history, the topology, and the policy. It can't change the network or schedule anything, and the only thing it can write is a plan file, after it asks you.

#### Step 9: Ask Claude for a plan

Start Claude Code:

```
claude
```

The first time Claude Code starts in a folder, it asks whether you trust the files in it, so choose to trust the folder. It then reports a new MCP server in `.mcp.json`, so choose the option to use it. Then check that it's connected:

```text
/mcp
```

`optics` should be listed as connected, with four tools. If it shows as failed, check that `uv sync` ran in this folder, then `/exit` and start `claude` again. Press **Esc** to close the list, then run the skill:

```text
/maintenance-plan 10
```

Claude calls the tools without asking because they're read-only. If the ranking tool says the ranking is missing, run this command and then run the skill again:

```
uv run python -m optics.explain
```

Claude then asks to write `plans/maintenance-window.md`. In Manual mode, the default, Claude asks before it edits a file or runs a command that could change something. Read what it's about to write before you approve.

The demo's settings stop Claude from reading this README, the sample-data generator, and the tests, so it has to work from the MCP tools. If it reports a refused read on one of those files, that's the reason.

Claude's wording will vary, but the facts must match the tools. A good plan has:

- All 10 optics from the ranking, spread across the three windows, with no more than 4 in any window.
- `dc2-leaf4:Ethernet1/49` and `dc2-spine2:Ethernet1/4` in different windows. One sits on the link from dc2-leaf4 to spine1 and the other on the link from dc2-leaf4 to spine2, so swapping both at once would cut the leaf off.
- `dc1-leaf3:Ethernet1/12` and `dc1-leaf4:Ethernet1/12` in different windows. They are the two links of server `dc1-app-12`.
- To check, ask Claude to show the `drain_impact` conflicts for the top 10. It lists exactly these two groups.
- The two payments optics, on `dc3-leaf5` and `dc1-leaf6`, in the Tuesday window.
- Reasons you can check against the Step 7 table, what's affected, and a rollback step for each optic, plus a short "Conflicts resolved" section.
- A statement that a person must approve the plan before anything is scheduled.

Approve the file, open `plans/maintenance-window.md`, and read it as the engineer who will sign off. Look for anything that didn't come from the tool results. Then leave Claude:

```text
/exit
```

## What You Saw

- Signals that come before an optic failure, such as falling power, climbing bias, and growing error counts, can be turned into features. A model built on them gave a median of 7 days of warning where the static alarm gave 1.
- A random split scored 0.87 and the time split scored 0.74. A model has to be tested on days after the ones it learned from, and measured the way operations works: precision among the 10 optics you can replace, days of warning, and how many failures you catch.
- Every recommendation came with reasons you can check against the readings, so an engineer can trust it or overrule it.
- Claude used read-only tools to turn the ranking into a plan that respected the topology and the change policy. It proposed the plan and a person approves it. On the autonomy scale from Level 0 (fully manual) to Level 5 (fully autonomous), that's Level 2 to 3, where the system recommends, or acts once a person approves.
