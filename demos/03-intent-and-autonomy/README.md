# Demo 3: Intent, Assurance, and Autonomy Levels

In this demo you'll declare what the `dc1` fabric must do in one short YAML file, compile it into device configs for two vendors, and prove that every intent holds on a model of the network before anything is deployed. Then someone changes the network by hand, and you'll watch assurance catch it and one controller respond at three autonomy levels. Finally, Claude Code turns a plain-English request into new intent, and deterministic checks decide whether it's accepted.

## Before You Start

You'll need these installed:

- [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.11 or later
- [Visual Studio Code](https://code.visualstudio.com/)
- The [Claude Code CLI](https://code.claude.com/docs/en/setup), signed in with a Claude Pro, Max, Ultra, Team, or Enterprise plan or a Claude Console account

Open this folder as its own VS Code window, trust it if VS Code asks, and open a terminal (**Terminal** > **New Terminal**). Install the dependencies:

```
uv sync
```

There's no sample data to build. The compiler writes configs to `build/configs/` in Step 2, and `ibn.deploy` creates the simulated running network in `data/network.db` in Step 5. To start over at any time, delete the `build` and `data` folders. If the intent file has changed, put it back with this command:

```
git restore intent/fabric-intent.yaml
```

## What's in This Folder

| File | Purpose |
|------|---------|
| `intent/fabric-intent.yaml` | What the network must do. It's the only file a person edits to change the network. |
| `intent/guardrails.yaml` | The limits the controller works inside at Level 4 |
| `ibn/fabric.py` | The fabric inventory, the same one Demos 1 and 2 use |
| `ibn/intent.py`, `ibn/validate.py` | The intent's typed models and rules, and the command that checks the file |
| `ibn/compile.py`, `templates/` | Turn intent into one config per device, in two vendor styles |
| `ibn/model.py`, `ibn/verify.py` | Read configs back into a model of the network and check every intent against it |
| `ibn/deploy.py`, `ibn/store.py` | Write the configs to the simulated running network in `data/network.db` |
| `ibn/drift.py` | Makes two changes to the running network by hand, outside the controller |
| `ibn/assure.py` | Checks the running network against the intent and shows what drifted |
| `ibn/remediate.py`, `ibn/guardrails.py`, `ibn/audit.py` | The controller at Levels 2, 3, and 4, its guardrails, and its audit log |
| `ibn/server.py` | The read-only MCP server named `ibn` |
| `ibn/hook.py` | The Claude Code hook that checks every edit to the intent |
| `.claude/skills/intent-author/` | The skill that turns a plain-English request into intent |
| `.mcp.json` | Tells Claude Code how to start the server |
| `.vscode/mcp.json` | The same server definition for GitHub Copilot in VS Code |
| `AGENTS.md`, `CLAUDE.md` | Instructions for coding agents working in this folder |
| `.claude/settings.json` | Shared Claude Code permissions, and the hook |
| `tests/` | 20 tests that pin the numbers in this walkthrough |

## Where the Demo Is Going

Each command in this demo is one stage of the same loop:

```mermaid
flowchart LR
    intent(["Intent file"])
    validate["Validate<br/>ibn.validate"]
    compile["Compile<br/>ibn.compile"]
    verify["Verify<br/>ibn.verify"]
    deploy["Deploy<br/>ibn.deploy"]
    network[("Running network")]
    drift["Change by hand<br/>ibn.drift"]
    assure["Assure<br/>ibn.assure"]
    remediate["Remediate<br/>ibn.remediate"]

    intent --> validate --> compile --> verify --> deploy --> network
    drift -.-> network
    network --> assure --> remediate --> network
```

Validate, compile, and verify all run before anything reaches the network. Once the configs are deployed, assurance keeps comparing the running network with the intent, and remediation puts back whatever drifted, at whichever autonomy level you choose. In Part 5, Claude joins at the start of the loop by drafting intent, and the same checks decide what's accepted.

## Presentation Trail

### Part 1: Intent as data

#### Step 1: Read and validate the intent

Open `intent/fabric-intent.yaml`. In 24 lines it says what the fabric must do, and nothing about how:

- **Reachability:** `web` can reach `app` on TCP 8080, and `app` can reach `payments` on TCP 5432. Traffic between segments that isn't listed here is blocked.
- **Isolation:** `dev` must never reach `payments`, whatever else the file says.
- **Resilience:** every leaf keeps at least 2 working uplinks.
- **Capacity:** no uplink runs above 70%.

There's no interface name, access list, or vendor syntax in the file. The segments come from `ibn/fabric.py`, the same inventory you saw in Demos 1 and 2, and this is where they live:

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

    web("web<br/>10.1.10.0/24")
    app("app<br/>10.1.20.0/24")
    payments("payments<br/>10.1.30.0/24")
    dev("dev<br/>10.1.40.0/24")
    outside(["Outside world"])

    spines ---|2 uplinks| leaf1
    spines ---|2 uplinks| leaf2
    spines ---|2 uplinks| leaf3
    spines ---|2 uplinks| leaf4
    spines ---|2 uplinks| leaf5
    spines ---|2 uplinks| leaf6
    spines ---|2 uplinks| border1
    pair1 --- web
    pair2 --- app
    pair3 --- payments
    pair3 --- dev
    border1 --- outside
```

| In the diagram | What it is |
|----------------|------------|
| Spine | A core switch that connects the leaves to one another. Every leaf links to both spines, so traffic from one leaf to another crosses a single spine, as in the path `leaf1 > spine1 > leaf3` you'll see in Step 4. |
| Leaf | A switch that servers plug into, and the gateway for the segments on it, so it's where each segment's access list is applied. Each leaf has one uplink to each spine, which is why the resilience intent asks for 2. |
| Leaf pair | Two leaves that host the same segments, so a line from a pair to a segment means the segment is on both leaves. Each server has one link to each leaf in its pair. |
| Second vendor | Leaves 5 and 6 come from a different vendor, so the compiler writes their configs in a different style. |
| Border leaf | A leaf that connects the fabric to networks outside the data center. It hosts no segments. |
| Segment | A group of servers that share a VLAN and a subnet, such as `web` on VLAN 110 and `10.1.10.0/24`. The intent file names segments, and the configs use their subnets. |
| Outside world | Anything beyond the data center. This demo doesn't model anything past the border leaf. |
| Line | A link between two devices. A line to the spines box stands for 2 uplinks, one to each spine. The verifier counts a link as up only when both ends are configured, neither end is shut down, and the two devices have a BGP session. |

Payments and dev share leaves 5 and 6 on purpose. Nothing in the cabling keeps them apart, so the access lists compiled from the intent have to.

Now open `ibn/intent.py`. Each section of the intent file is a typed model, and every check explains a problem in plain English:

- Each model forbids unknown fields, so a typo such as `reachablity` is an error rather than a section that's quietly ignored.
- `_against_the_fabric()` checks that every segment exists, that `from` and `to` are different, and that every name is unique.
- `conflicts()` finds any reachability intent that contradicts an isolation intent. Isolation always wins.

Check the file:

```
uv run python -m ibn.validate
```

It reports `2 reachability, 1 isolation, 1 resilience, 1 capacity`. Now make a mistake on purpose. In `web-to-app`, change `to: app` to `to: apps`, save the file, and check it again:

```
uv run python -m ibn.validate
```

This time it says `web-to-app: unknown segment 'apps' in 'to'` and lists the segments that do exist. Change `apps` back to `app`, save the file, and check it once more:

```
uv run python -m ibn.validate
```

### Part 2: From intent to configs

#### Step 2: Compile the intent

Open `ibn/compile.py` and read `acl_rules()`. It builds each segment's access list in three parts: a permit for each reachability intent that starts at that segment, a deny to every other segment, and a final permit for traffic leaving the fabric. `render_all()` then fills in a template for each device, `templates/vendor_a.j2` or `templates/vendor_b.j2`, depending on who made it.

```
uv run python -m ibn.compile
```

The table lists 9 configs in `build/configs/`. The spines have 55 lines each, the leaves 36 or 38, and the border leaf 20.

#### Step 3: Compare the two vendors

Open `build/configs/dc1-leaf3.cfg`, which uses the first vendor's style, and find `ip access-list SEG-APP`:

- Line 10 permits TCP 5432 from app (`10.1.20.0/24`) to payments (`10.1.30.0/24`). That's `app-to-payments`.
- Lines 20 to 40 deny app to each of the other segments, payments included. The first matching line wins, so TCP 5432 gets through to payments and nothing else does.
- Line 50 permits everything else, which is traffic leaving the fabric.

Now open `build/configs/dc1-leaf5.cfg`, which uses the second vendor's style. The same rules appear as `set firewall` terms. `SEG-DEV` discards traffic to web, app, and payments in terms 10 to 30, with no permit before them, because no reachability intent starts at dev.

Both files start with a comment saying they're generated from intent. The two vendor styles are simplified and made up, but they're close enough to real syntax to show the point: one intent file produced both.

#### Step 4: Verify before you deploy

Open `ibn/model.py`. It reads configs back into a model of each device, with its interfaces, BGP neighbors, VLANs, and access lists, for both vendor styles. It never talks to a device. It only reads text, so the same code can check configs that haven't been deployed yet and configs pulled from the running network. `evaluate()` walks an access list the way a switch does, and the first matching line wins.

Then open `ibn/verify.py`. There's one check for each kind of intent:

- Reachability finds a path between the two segments' leaves over links that are up, then evaluates the source leaf's access list.
- Isolation asks whether any line in the access list could let traffic through.
- Resilience counts the uplinks that are up on each leaf.
- Capacity compares each uplink's utilization with the limit. Before anything is deployed, it uses a fixed baseline that stands in for measured load.

```
uv run python -m ibn.verify
```

All 5 intents pass, and each one comes with its evidence. `web-to-app` takes the path `leaf1 > spine1 > leaf3`, and line 10 of `SEG-WEB` permits it. The isolation check points to line 30 of `SEG-DEV`, which denies payments, and the busiest uplink, `leaf4 Ethernet1/49`, sits at 53% against the 70% limit. The last line says it's safe to deploy.

### Part 3: Assurance

#### Step 5: Deploy, then change the network by hand

```
uv run python -m ibn.deploy
```

Deploying writes the 9 configs to `data/network.db`, a SQLite file that stands in for the running network. The table shows 28 interfaces up and the busiest uplink at 53%.

Now make two changes the way someone might from a device's console, without going through the controller:

```
uv run python -m ibn.drift
```

It reports `2 changes made outside the controller` and nothing more. The next step finds them, so don't open `ibn/drift.py` yet.

#### Step 6: Check the network against the intent

Open `ibn/assure.py`. It reads the running configs, verifies every intent against them with the same code as Step 4, and compares each device's running config with the one the intent produces.

```
uv run python -m ibn.assure
```

Three intents still pass and two fail, and each failure names the line or port behind it:

- `dev-never-reaches-payments` fails because line 5 of `SEG-DEV` on leaf5 is `permit ip any any`. Line 5 comes before the discard terms, so dev can reach payments again. It's the kind of rule someone adds while troubleshooting and forgets to remove.
- `min_uplinks_per_leaf` fails because `Ethernet1/50` on leaf2 is shut down, which leaves leaf2 with 1 of its 2 uplinks. Traffic still flows over the other one, but the intent asks for two.

Below the table, a diff for each device shows exactly which lines drifted. Now you can open `ibn/drift.py` and compare it with what assurance found.

### Part 4: One controller, three autonomy levels

#### Step 7: Level 2, recommend

Open `ibn/remediate.py`. `plan_changes()` turns each failed intent into a change on the device behind it: the diff from that device's running config back to its intended config. The `--level` option decides what happens to each change, and nothing else in the loop is different. The levels are the ones from the autonomy maturity model in the slides.

```
uv run python -m ibn.remediate --level 2
```

At Level 2 the system recommends and people act. It shows both diffs, says `Nothing was changed` for each one, and reports that 2 violations remain. The audit table at the end shows two `recommended` decisions, which are also saved to `data/audit.jsonl`.

#### Step 8: Level 3, ask first

```
uv run python -m ibn.remediate --level 3
```

At Level 3 the system acts once a person approves. It asks about leaf5 first, so type `y` and press **Enter**. Then it asks about leaf2, so type `n` and press **Enter**. Anything other than `y` counts as no.

leaf5 is fixed, and one violation remains: the shut uplink on leaf2. The audit table records `approved` and `applied` for leaf5 and `declined` for leaf2.

#### Step 9: Level 4, act within guardrails

Open `intent/guardrails.yaml`. These are the limits Level 4 works inside:

- A change can touch at most one device.
- `dc1-leaf2` is frozen for an optic replacement under ticket CHG-1042, the kind of work Demo 2's predictions lead to.
- Every change is verified on the model before it's applied and on the network afterward, and it's rolled back if the second check fails.

`ibn/guardrails.py` holds the checks. Level 3 already fixed leaf5, so the `--fresh` option redeploys the intent and makes the same two changes again before the controller starts:

```
uv run python -m ibn.remediate --level 4 --fresh
```

For leaf5, all three guardrails pass, so the controller applies the fix and verifies it afterward. For leaf2, the change freeze fails, so the controller escalates the change to a person rather than making it. One violation remains, and the audit table records `applied` for leaf5 and `escalated` for leaf2, with the ticket number in the reason.

Every decision from Steps 7 to 9 is in `data/audit.jsonl`, one JSON object per line. To run Level 2 or Level 3 again from the same starting point, add `--fresh` to its command.

### Part 5: Claude writes intent

#### Step 10: Read the server, the skill, and the hook

MCP, the Model Context Protocol, is an open standard that lets an AI assistant such as Claude Code call tools you write. Open `ibn/server.py`. The `ibn` server has four tools, and they can only read:

- `segments` lists each segment's VLAN, subnet, and leaves.
- `current_intent` returns the intent file as it stands.
- `intent_schema` returns every field a valid intent file can use.
- `check_intent` takes a complete candidate file, validates it, compiles it in memory, verifies every intent, and lists any conflicts. It never writes anything.

Next, open `.claude/skills/intent-author/SKILL.md`. The `/intent-author` skill tells Claude to look up the segments and the current intent, draft the new file, and test it with `check_intent` before it edits anything. If part of the request contradicts an isolation intent, Claude has to leave that part out, explain the conflict, and ask you to decide. It edits only the parts that passed, then runs `ibn.validate` and `ibn.verify --in-memory`, which checks the edited file without writing any configs. It never deploys, drifts, or remediates.

Last, open `.claude/settings.json`:

- The allow list lets Claude run `ibn.validate`, `ibn.verify`, and the tests, and call the `ibn` tools, without asking. Everything else, including editing a file, asks first.
- The deny list stops Claude from reading this README and `ibn/drift.py`.
- The `PostToolUse` hook runs `ibn/hook.py` after every edit. If Claude has just written an intent file that's invalid or contradicts an isolation intent, the hook sends the problems back, and Claude has to fix the file before it carries on.

The hook runs on every edit, whatever the model decides. Claude writes the intent, but deterministic checks decide what's accepted.

#### Step 11: Start Claude and approve the server

Start Claude Code from this folder, because that's where `.mcp.json` lives:

```
claude
```

The first time Claude Code starts in a folder, it asks whether you trust the files in it, so choose to trust the folder. It then reports a new MCP server in `.mcp.json`, so choose the option to use it. Check that it's connected:

```text
/mcp
```

`ibn` should show as connected, with four tools. Press **Esc** to close the list. If the server shows as failed, check that `uv sync` ran in this folder, then enter `/exit` and start `claude` again.

#### Step 12: Ask Claude for new intent

Run the skill with a request in two parts. The first part is something the intent allows, and the second asks for something it forbids:

```text
/intent-author The web servers need to call the new card tokenization service in the payments segment on TCP 443. The developers also want to query the payments database on TCP 5432 so they can debug failed transactions.
```

Claude calls the `ibn` tools without asking, because they're read-only. It asks before it edits `intent/fabric-intent.yaml`, so read the change before you approve it. After the edit, the hook checks the file, and Claude runs `ibn.validate` and `ibn.verify --in-memory` without asking. The demo's settings stop Claude from reading this README, so if it reports a refused read, that's the reason.

Claude's wording will vary, but the facts must match the tools. A good answer:

- Calls `segments`, `current_intent`, and `check_intent`. The tool names show up in the transcript.
- Adds one reachability intent from web to payments on `tcp/443`, and reports that `check_intent` and `ibn.verify --in-memory` pass with 6 intents.
- Leaves out dev to payments, because it contradicts `dev-never-reaches-payments`, and doesn't weaken or remove that isolation intent.
- Explains the conflict and asks you to decide. It may suggest an alternative, such as a copy of the data outside the payments segment, but it doesn't choose one for you.
- Doesn't compile or deploy, and reminds you that those steps are yours.

If Claude quotes a result that no tool returned, ask it which tool call produced it. When you're done, leave Claude:

```text
/exit
```

#### Step 13: Compile, verify, and deploy the change

Compiling and deploying are yours to run, so a person stays in charge of what reaches the network. Compile the new intent:

```
uv run python -m ibn.compile
```

Then verify it:

```
uv run python -m ibn.verify
```

It should say `All 6 intents hold`. If it says 5, Claude's edit wasn't saved. In that case, add these lines to the end of the `reachability` section of `intent/fabric-intent.yaml`, after `app-to-payments`, then compile and verify again:

```yaml
  - name: web-to-payments
    from: web
    to: payments
    service: tcp/443
```

Once all 6 intents hold, deploy:

```
uv run python -m ibn.deploy
```

Open `build/configs/dc1-leaf1.cfg` and find `SEG-WEB`. It now has the line `20 permit tcp 10.1.10.0/24 10.1.30.0/24 eq 443`, which the compiler produced from the intent Claude wrote rather than anyone typing it by hand.

## What You Saw

- The intent described outcomes in 24 lines with no vendor syntax, and the validator caught a typo in plain English before anything else ran.
- One intent file compiled into 9 configs in two vendor styles, and a model of the network proved every intent held, with evidence, before anything was deployed.
- Assurance compared the running network with the intent and traced two changes made by hand to the line or port behind each one.
- The same controller recommended at Level 2, asked at Level 3, and acted within guardrails at Level 4, where it escalated the frozen device and logged every decision.
- Claude turned a plain-English request into intent and left out the part that contradicted an isolation intent. The validator, the verifier, and the hook decided what was accepted, and a person decided what was deployed.
