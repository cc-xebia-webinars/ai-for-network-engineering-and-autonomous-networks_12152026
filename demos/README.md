# Demos

These four demos follow the webinar from telemetry to autonomy. They all run on your own machine: a seeded Python simulator stands in for the network, so there's nothing to provision, no lab hardware, and no cloud account, and every machine gets the same numbers. Demos 1 to 3 share one small data center fabric. Demo 4 designs a separate fabric for a GPU training cluster. In every demo, plain Python does the analytics or the intent work, and then Claude Code works on top of it through a small, read-only MCP server, so the AI answers from your own tools and data. MCP, the Model Context Protocol, is an open standard that lets an AI assistant such as Claude Code call tools you write. In these demos the tools are Python functions in each demo's `server.py`, and they can only read.

| # | Demo | Description | Time |
|---|------|-------------|------|
| 1 | [Telemetry, Data Readiness, and Anomaly Detection](./01-telemetry-and-anomalies/README.md) | Clean up five weeks of messy telemetry, compare static thresholds with learned baselines and an Isolation Forest, correlate alerts into incidents, and ask Claude what went wrong. | 17 min |
| 2 | [Predicting Optic Failures](./02-predicting-failures/README.md) | Turn optics readings into features, see why a random train and test split gives a score that's too good to trust, rank this week's riskiest optics with reasons, and have Claude draft a maintenance plan that respects the topology. | 17 min |
| 3 | [Intent, Assurance, and Autonomy Levels](./03-intent-and-autonomy/README.md) | Declare intent, compile it for two vendors, prove it before deployment, catch drift, and run one controller at Levels 2, 3, and 4, then have Claude write new intent that a validator and a verifier must accept. | 18 min |
| 4 | [Designing a Fabric for GPU Clusters](./04-gpu-fabric-design/README.md) | Size a rail-optimized fabric, simulate an all-reduce step to see ECMP collisions, placement, and a failed link slow a training job, and have Claude compare designs with the team's own tools. | 17 min |

## Getting Ready

Every demo needs these tools:

- [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.11 or later. It installs Python 3.14 for you if you don't have it.
- [Visual Studio Code](https://code.visualstudio.com/).
- The [Claude Code CLI](https://code.claude.com/docs/en/setup), signed in with a Claude Pro, Max, Ultra, Team, or Enterprise plan or a Claude Console account.

Clone this repository, then run `uv sync` in each demo folder while you're online. After that, everything runs offline except Claude Code itself.

Open each demo as its own VS Code window. From the root of your clone, that's `code demos/01-telemetry-and-anomalies` for the first one. On macOS, install the `code` command first: open the Command Palette and run **Shell Command: Install 'code' command in PATH**. Opening the demo folder directly keeps Claude focused on that demo's files and starts the right MCP server. If VS Code asks whether you trust the authors of the files in the folder, select **Yes, I trust the authors**. The first time you start `claude` in a demo folder, it asks whether you trust the files in it, so choose to trust the folder. It then says it found a new MCP server in `.mcp.json` and asks whether to use it, so choose the option to use this MCP server. Claude Code won't start a project's MCP servers until you've done both. If `/mcp` later shows the server as failed, check that `uv sync` ran in that folder, then type `/exit` and start `claude` again.

### Claude Code in the Terminal

The demos run the Claude Code CLI in VS Code's integrated terminal (**Terminal** > **New Terminal**), with the editor beside it for reading files and charts. Start it with `claude`. Each demo's shared settings start new sessions in Manual mode, where Claude asks before it edits a file or runs a command that could change something, and they let Claude call the demo's read-only MCP tools without asking. Press **Shift+Tab** to see the other permission modes; the demos don't need them. The settings also stop Claude from reading the walkthrough and any file that holds the answers, such as the code that generates the sample data, so it has to work from the tools the way an engineer would. If Claude says it can't read one of those files, that's intended.

## The Sample Data

Nothing in these demos talks to a real network. Each demo generates its own sample data from a fixed seed the first time a command needs it, writes it to a SQLite database in the demo's `data` folder, and writes charts to its `output` folder. Neither folder is committed, and each demo's `README.md` shows the command that rebuilds the data from scratch.

Demos 1 to 3 share one fabric design, described in each of those demos' `fabric.py`: two spines, six leaves in three pairs, and a border leaf, with leaves 5 and 6 from a second vendor that names its ports differently. Demo 2 uses three sites built from that design.

## The AI's Answers Will Vary

The Python in each demo prints the same numbers on every machine. Claude won't word its answers the same way for you as it did for us, so the walkthroughs tell you what a good answer contains rather than what to expect word for word. Every fact Claude reports should come from one of the demo's tools; if it states something the tools didn't return, that's worth questioning, and it's one of the habits these demos are meant to build.

## What the AI Costs

The Python in every demo is free to run. Claude Code's usage counts against your Claude plan or your API account. Each demo's Claude Code step is a single prompt or skill, so the cost is small, and you can see it with `/usage` in Claude Code.

## Using GitHub Copilot Instead

The workflow doesn't depend on Claude Code. Each demo also has a `.vscode/mcp.json`, so GitHub Copilot's agent mode in VS Code can start the same MCP server. Open the Chat view, choose **Agent**, start the server when VS Code offers to, and send the same prompt the walkthrough uses. `AGENTS.md` in each demo is read by Copilot too. The skills in Demos 2 and 3 are written for Claude Code, but they're plain Markdown, so you can paste their steps into the chat.

## Tested Versions

The walkthroughs were written in December 2026 against Python 3.14, uv 0.11, and the Claude Code 2.1 CLI. Each demo pins its Python packages to exact versions in `pyproject.toml` and `uv.lock`, so `uv sync` installs what the demos were tested with. If a Claude Code command or menu doesn't match a walkthrough, check the [Claude Code documentation](https://code.claude.com/docs) for its current name, and carry on with the step.
