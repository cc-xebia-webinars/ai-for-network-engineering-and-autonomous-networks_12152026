# Demo 4: Designing a Fabric for GPU Clusters

Training traffic doesn't look like the traffic your enterprise network carries, and a fabric that works well for one can be a poor fit for the other. In this demo you'll size a rail-optimized leaf-spine fabric for a 512-GPU cluster and simulate one all-reduce step (the moment every GPU shares its results with every other GPU) to see how routing and job placement change its speed. You'll also see what a single weak link does to the whole job. Then you'll give Claude Code the team's own calculator and simulator and ask it to recommend a design for a bigger cluster, with the numbers to back it up.

## Before You Start

You'll need these installed:

- [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.11 or later
- [Visual Studio Code](https://code.visualstudio.com/), where you'll read the code, open the charts and run the terminal commands
- The [Claude Code CLI](https://code.claude.com/docs/en/setup), signed in with a Claude Pro, Max, Ultra, Team, or Enterprise plan or a Claude Console account

Open this folder as its own VS Code window, and trust it if VS Code asks. Open a terminal in VS Code (**Terminal** > **New Terminal**) and install the dependencies:

```
uv sync
```

There's no database in this demo. Everything is computed from the YAML files in `clusters/`, and the charts land in `output/` when you run the simulator.

### Why AI training traffic is different

Three characteristics of training traffic explain most of what you'll see in this demo:

- **Collectives are synchronized.** After each training step, an **all-reduce** gives every GPU the sum of all the GPUs' gradients, so every GPU sends and receives at the same moment and the whole cluster talks at once.
- **A few huge flows carry everything.** Each GPU sends long-lived flows at close to its full NIC speed. These are called **elephant flows**, and most of the traffic stays east-west between servers.
- **The slowest flow sets the pace.** The step isn't done until the last flow finishes, so the tail matters much more than the average.

## What's in This Folder

| File | Purpose |
|------|---------|
| `clusters/train-512.yaml` | The 512-GPU cluster at 1:1 oversubscription |
| `clusters/train-512-2to1.yaml` | The same cluster at 2:1 |
| `aifabric/cluster.py` | Loads and validates a cluster spec |
| `aifabric/design.py` | Sizes the fabric: leaves, spines, links, transceivers, bisection bandwidth |
| `aifabric/simulate.py` | Simulates one ring all-reduce step with ECMP or packet spraying |
| `aifabric/server.py` | The `aifabric` MCP server, which gives Claude the design and simulation tools |
| `.mcp.json` | Tells Claude Code how to start the server |
| `.claude/settings.json` | Shared permissions for Claude Code |
| `AGENTS.md` and `CLAUDE.md` | Instructions for coding agents |
| `tests/` | Tests that pin the numbers in this walkthrough |

## Presentation Trail

### Part 1: Sizing the fabric

#### Step 1: Read the cluster spec

Open `clusters/train-512.yaml`. Each field has a comment written for a network engineer. The cluster has 64 servers with 8 GPUs each, and every GPU has its own 400G NIC. The switches have 64 ports of 400G, which makes each one a 51.2 Tbps switch. The `oversubscription` field is the ratio of GPU-facing capacity to uplink capacity on a leaf, so `1` means 1:1. At 2:1 a leaf can take in twice as much traffic from its GPUs as it can send up to the spines, which makes the fabric **oversubscribed**.

The design is **rail-optimized**. GPU number *k* on every server plugs into the leaves for rail *k*, so each server has one cable to each of eight different leaves. When a collective moves data between GPU *k* on neighboring servers, the traffic stays on rail *k* and often never leaves its leaf. A two-tier leaf-spine fabric ties the rails together, with the leaves below and the spines above.

```mermaid
flowchart TB
    spines["Spines 0 to 7"]

    r0leaf0["Rail 0, Leaf 0"]
    r1leaf0["Rail 1, Leaf 0"]
    r7leaf0["Rail 7, Leaf 0"]
    r0leaf1["Rail 0, Leaf 1"]
    r1leaf1["Rail 1, Leaf 1"]
    r7leaf1["Rail 7, Leaf 1"]

    %% The halves are declared second to first because some Mermaid versions lay them out right to left.
    subgraph half2["Servers 32 to 63"]
        h2gpu0["GPU 0"]
        h2gpu1["GPU 1"]
        h2gpu7["GPU 7"]
    end
    subgraph half1["Servers 0 to 31"]
        h1gpu0["GPU 0"]
        h1gpu1["GPU 1"]
        h1gpu7["GPU 7"]
    end

    spines ---|32 uplinks| r0leaf0
    spines ---|32 uplinks| r1leaf0
    spines ---|32 uplinks| r7leaf0
    spines ---|32 uplinks| r0leaf1
    spines ---|32 uplinks| r1leaf1
    spines ---|32 uplinks| r7leaf1
    r0leaf0 ---|32 GPUs| h1gpu0
    r1leaf0 ---|32 GPUs| h1gpu1
    r7leaf0 ---|32 GPUs| h1gpu7
    r0leaf1 ---|32 GPUs| h2gpu0
    r1leaf1 ---|32 GPUs| h2gpu1
    r7leaf1 ---|32 GPUs| h2gpu7
```

The diagram shows the 1:1 design with rails 0, 1, and 7 only. Rails 2 to 6, and GPUs 2 to 6 on every server, are wired the same way.

| In the diagram | What it is |
|----------------|------------|
| Spine | A switch that connects the leaves to one another. The 1:1 design has eight, and every leaf links to all of them, so the diagram draws them as one box. |
| Leaf | A switch that GPUs plug into. The diagram numbers each leaf within its rail, as Leaf 0 or Leaf 1. The simulator numbers all 16 leaves from 0 to 15 instead, so "Rail 7, Leaf 0" and "Rail 7, Leaf 1" in the diagram are `leaf 14` and `leaf 15` in its output. |
| Rail | The leaves that serve one GPU position on every server. Each leaf has room for 32 GPUs, so every rail needs two leaves. Servers 0 to 31 use Leaf 0 in each rail, and servers 32 to 63 use Leaf 1. |
| Server | A machine with 8 GPUs. The cluster has 64, and the diagram draws each half of them as one box. |
| GPU | Each GPU has its own 400G NIC and its own cable to a leaf. GPU *k* on every server plugs into rail *k*, so a GPU box stands for that GPU on all 32 servers in its half. |
| Line | A group of links, with the count on its label. Every link has a transceiver at each end, which is what Step 2 counts. |

Now open `clusters/train-512-2to1.yaml`. It's identical except for `oversubscription: 2`.

#### Step 2: Size both designs side by side

Run the design calculator on both specs:

```
uv run python -m aifabric.design clusters/train-512.yaml clusters/train-512-2to1.yaml
```

Open `aifabric/design.py` as you read the table. The oversubscription decides how each leaf's ports are split between downlinks and uplinks, 32/32 at 1:1 and 42/21 at 2:1 (one port stays unused so the ratio stays exact). The leaves per rail, spines, links and transceivers all follow from that split.

What to look for:

- Both designs need **16 leaves** (2 per rail), but the 1:1 design needs **8 spines** and **512** leaf-to-spine links, where the 2:1 design needs **6 spines** and **336** links.
- Transceivers drop from **2,048** to **1,696**. That count includes both ends of every link, the NIC side too, and assumes every link is optical.
- **Bisection bandwidth**, the capacity across the middle of the fabric when half the GPUs talk to the other half, drops from **102.4 Tbps** to **67.2 Tbps**, which is **400 Gbps** and **262.5 Gbps** per GPU.

The table lists the 2:1 design as **1.52:1 as built**. Each leaf has 21 uplinks but serves only 32 GPUs (one per server on its rail), not the 42 its downlink ports could take. The as-built ratio is the GPUs on a leaf divided by its uplinks, 32 / 21, and that's the figure that matters for traffic.

```mermaid
flowchart TB
    spines["Spines 0 to 5"]

    r0leaf0["Rail 0, Leaf 0"]
    r1leaf0["Rail 1, Leaf 0"]
    r7leaf0["Rail 7, Leaf 0"]
    r0leaf1["Rail 0, Leaf 1"]
    r1leaf1["Rail 1, Leaf 1"]
    r7leaf1["Rail 7, Leaf 1"]

    %% The halves are declared second to first because some Mermaid versions lay them out right to left.
    subgraph half2["Servers 32 to 63"]
        h2gpu0["GPU 0"]
        h2gpu1["GPU 1"]
        h2gpu7["GPU 7"]
    end
    subgraph half1["Servers 0 to 31"]
        h1gpu0["GPU 0"]
        h1gpu1["GPU 1"]
        h1gpu7["GPU 7"]
    end

    spines ---|21 uplinks| r0leaf0
    spines ---|21 uplinks| r1leaf0
    spines ---|21 uplinks| r7leaf0
    spines ---|21 uplinks| r0leaf1
    spines ---|21 uplinks| r1leaf1
    spines ---|21 uplinks| r7leaf1
    r0leaf0 ---|32 GPUs| h1gpu0
    r1leaf0 ---|32 GPUs| h1gpu1
    r7leaf0 ---|32 GPUs| h1gpu7
    r0leaf1 ---|32 GPUs| h2gpu0
    r1leaf1 ---|32 GPUs| h2gpu1
    r7leaf1 ---|32 GPUs| h2gpu7
```

This diagram shows the 2:1 design the same way as the one in Step 1. Everything below the spines is identical. The only differences are 6 spines instead of 8, and 21 uplinks per leaf instead of 32.

The 2:1 design is cheaper, so the next part looks at what you give up for it.

### Part 2: Simulating one all-reduce step

#### Step 3: Read the simulator's core

Open `aifabric/simulate.py`. It models one ring all-reduce step at flow level. These are the pieces to read:

- In `simulate`, each rail's GPUs form a ring across the servers, so every GPU sends one elephant flow to the same-numbered GPU on the next server. That pattern is a **ring all-reduce**.
- `ring_order` is the **placement**. With `rail` placement, ring neighbors are servers on the same leaf, so only a few flows cross the spines. With `scattered` placement, the servers come from a seeded shuffle, which is what a busy shared cluster tends to hand a job.
- `ecmp_hash` is the **ECMP** step (equal-cost multipath). The fields that identify a flow (source and destination IP, a source port, and the destination port 4791 that RoCEv2 uses) go through `zlib.crc32`, and the result picks one uplink. The hash knows nothing about load, so two big flows can land on the same link by chance. RoCEv2 is the protocol the NICs use to move GPU memory over Ethernet.
- With `spray` routing, each flow is spread evenly over every uplink instead. That's **packet spraying**, which Ultra Ethernet (an industry standard for AI networking) and vendors' adaptive routing aim to provide, and it needs NICs that can cope with packets arriving out of order.
- A link shared by *n* flows gives each of them 1/*n* of its capacity, and a flow runs at the rate of its most crowded link. The step ends when the slowest flow does. It's a simple flow-level approximation, and the last section of this README lists what a packet-level simulator would add.

#### Step 4: Run ECMP with scattered placement

```
uv run python -m aifabric.simulate clusters/train-512.yaml --routing ecmp --placement scattered
```

In the table, **288** of the 512 flows cross the spines. The hottest link column counts the flows on the busiest link, which here is **4**, so each of those flows gets a quarter of the link's speed. That's the 0.25 in the slowest flow column, measured as a fraction of full NIC speed, and it makes the step take **80.0 ms** against an ideal of 20.0 ms, which is **4.00x**. The line under the table names that link as leaf 14, uplink 15, in the direction from the spine. Most links are lightly loaded while a handful are crowded, the same way balls land unevenly when you drop them into bins, and with so few large flows some collisions are close to certain.

Open `output/link-load-train-512-ecmp-scattered.png`. The histogram counts every leaf-spine link in both directions, so each cable appears twice, once going up and once coming down. The bars show how many links carry 0, 1, 2, 3 or 4 flows, and the orange ones are over capacity.

#### Step 5: Run spraying with the same placement

```
uv run python -m aifabric.simulate clusters/train-512.yaml --routing spray --placement scattered
```

The same 288 flows cross the spines, but each one is spread across all 32 uplinks of its leaf. No link is over capacity, and the step takes **20.0 ms**, or **1.00x** ideal.

Open `output/link-load-train-512-spray-scattered.png`. It has a single bar, at 0.56. Spraying spreads every flow thinly across the uplinks, so each link carries a fraction of a flow instead of whole flows, and here every link carries about the same amount. A load of 0.56 means a little over half of one flow's traffic, and anything under 1.0 fits within the link.

#### Step 6: Compare all four combinations

```
uv run python -m aifabric.simulate clusters/train-512.yaml --compare
```

Read the table in the terminal, where the lines under it name the hottest link in each run. Then open `output/routing-and-placement-train-512.png` to see the distribution of link loads for all four combinations. The step times are:

| Routing and placement | Step time against ideal |
|-----------------------|-------------------------|
| ECMP, rail | 1.00x |
| ECMP, scattered | 4.00x |
| Spray, rail | 1.00x |
| Spray, scattered | 1.00x |

Rail placement sends only **16** flows across the spines, so even ECMP is fine. The hottest link for ECMP with rail placement is leaf 15, uplink 4. Scattering the job sends **288** flows across, and then ECMP's collisions decide the step time. Good placement and spraying each fix the problem on their own, one by keeping traffic off the spines and the other by spreading it evenly.

Run the 2:1 design too:

```
uv run python -m aifabric.simulate clusters/train-512-2to1.yaml --compare
```

This run writes `output/routing-and-placement-train-512-2to1.png`, so the first chart stays in place. At 512 GPUs the 2:1 design handles spraying just as well, at **1.00x**. In the scattered job, 224 of the 512 flows stay on a leaf and the other 288 are spread over 16 leaves, so each leaf sends about 18 flows across the spines. With 21 uplinks the sprayed traffic fits, and the hottest link carries 0.86 of a flow. In the 1:1 design the same traffic gives 0.56 over 32 uplinks. Keep that gap in mind for the next part, where the cluster gets bigger.

#### Step 7: Break a link

The `--fail-link` and `--degrade-link` options use the defaults, ECMP routing and rail placement. In that run 16 flows cross the spines, one per leaf, so 16 uplinks carry a flow. Leaf 15, uplink 4 is one of them, as you saw in the `--compare` output. Both options take a link as `<leaf>:<uplink>`, so `15:4` means leaf 15, uplink 4. First, take that uplink away:

```
uv run python -m aifabric.simulate clusters/train-512.yaml --fail-link 15:4
```

The flow is hashed again onto a surviving uplink, the hottest link moves to uplink 29, and the step still takes **1.00x**. With only 16 flows crossing the spines, the 1:1 fabric has plenty of headroom to absorb a dead link.

Now halve that link's speed instead, which is what a failing optic or a flapping cable might do:

```
uv run python -m aifabric.simulate clusters/train-512.yaml --degrade-link 15:4
```

The one flow on that link runs at half speed, and because every other flow has to wait for it, the whole step takes **40.0 ms**, or **2.00x** ideal. That's why a degraded link that stays up can hurt more than a dead one, since the routing still sees it as healthy and keeps using it.

### Part 3: Claude as a design assistant

#### Step 8: Start Claude and approve the server

**MCP**, the Model Context Protocol, is an open standard that lets an AI assistant such as Claude Code call tools you write. Here the tools are Python functions in `aifabric/server.py`, and they're read-only.

In the terminal, start Claude Code from this folder, because that's where `.mcp.json` lives:

```
claude
```

The first time Claude Code starts in a folder, it asks whether you trust the files in it, so choose to trust the folder. It then reports a new MCP server in `.mcp.json`, and you should choose the option to use it. Check that it's connected:

```text
/mcp
```

`aifabric` should show as connected, with three tools: `design_fabric`, `simulate_allreduce` and `list_cluster_specs`. They run the same code you just ran. Press **Esc** to close the list. If `/mcp` shows the server as failed, check that `uv sync` ran in this folder, then enter `/exit` and start `claude` again.

#### Step 9: Ask for a recommendation

The design and simulation work happens in the tools. Claude decides which ones to call and with what inputs, so every figure it reports should come from a tool result. The demo's settings stop it from reading this README, which is why you might see it report a refused read. Send this prompt:

```text
We're planning a training cluster with 1,024 GPUs, 8 GPUs per server, a 400G NIC per GPU, and 64-port 400G switches. Using the aifabric tools, compare at least three designs and recommend the one with the fewest transceivers that keeps an all-reduce step within 10% of ideal when jobs are scattered across the cluster. Show the numbers behind your recommendation.
```

Claude's wording will vary from run to run, but the numbers it reports should match what the tools return. A good answer has these parts:

- Several `design_fabric` and `simulate_allreduce` calls, summarized in a table. The tool names show up in the transcript as Claude calls them. If it runs the `uv run` commands instead, the numbers are the same, but ask it to use the aifabric tools so you can see the MCP server at work.
- ECMP fails at every oversubscription Claude tries. At 1:1 with scattered jobs it's about **6.00x** ideal, so no ECMP design is a candidate.
- With spraying, the numbers to expect are:

| Oversubscription | Transceivers | Step against ideal |
|------------------|--------------|--------------------|
| 1:1 | 4,096 | 1.00x |
| 1.5:1 | 3,648 | 1.00x |
| 1.75:1 | 3,520 | 1.09x |
| 2:1 | 3,392 | 1.19x |
| 3:1 | 2,816 | 1.81x |

- A recommendation of spraying (or adaptive routing) at 1.75:1, which uses the fewest transceivers of the designs that stay under 1.10x. If Claude only tries whole and half ratios, it'll stop at 1.5:1. That answer is safe but not the cheapest, so ask it to try values between 1.5:1 and 2:1. A recommendation of 2:1 or of ECMP doesn't meet the target.
- A caveat that every result assumes the NICs and switches can spray packets and handle out-of-order delivery.

The tool rounds the requested ratio to whole ports, so the as-built ratio comes out lower than the one Claude asks for. A 1.5:1 request, for example, is 1.28:1 as built.

If Claude quotes a number no tool returned, ask it which tool call produced it.

When you're done, leave Claude:

```text
/exit
```

## What You Saw

- AI training traffic is a handful of huge, synchronized flows, so one crowded link can set the pace for the whole job.
- A rail-optimized leaf-spine design keeps most collective traffic on one leaf, and sizing it comes down to a few numbers: leaves, spines, links and transceivers.
- ECMP hashing collides big flows on a few links (4.00x ideal when the job is scattered), and spraying or good placement avoids that.
- One degraded link slows the whole job (2.00x), and oversubscription starts to cost you once jobs are scattered across a bigger cluster.
- Claude worked out its recommendation by calling your calculator and simulator, and it showed the numbers behind it.

## What This Model Leaves Out

This is a teaching model, and it leaves out a lot of what real teams deal with:

- **Lossless Ethernet and InfiniBand.** Real GPU fabrics run RoCEv2 with PFC, which pauses a sender before a switch buffer overflows, and ECN, which marks packets to tell senders to slow down. Others use InfiniBand. Tuning either one is a big part of the job.
- **Congestion control.** The simulator splits a link evenly among flows. Real transports react to queue depth, so they behave differently.
- **Packet-level behavior.** Out-of-order delivery, queue depths and very short traffic spikes all need a packet-level simulator.
- **Vendor reference architectures.** Real designs also weigh cable types, power, failure domains and a third tier for larger clusters, so start from a vendor's validated design.

Managed cloud GPU clusters make these same choices for you. You don't provision any of it, but the provider's network team has already made the trade-offs you saw in this demo.
