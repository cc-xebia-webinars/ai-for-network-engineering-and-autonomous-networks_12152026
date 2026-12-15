---
description: Turn a plain-English request about what the network should do into a change to the fabric intent file, and prove it before anything is deployed. Use when someone asks to allow, block, protect, or limit traffic between segments.
argument-hint: <what you want the network to do, in plain English>
---

# Author network intent from a plain-English request

The request is: $ARGUMENTS

If no request was given, ask what the network should do. Your job is to describe outcomes in `intent/fabric-intent.yaml`. You don't write device configs, because the compiler does that.

1. Call `segments` and `current_intent` from the `ibn` MCP server to see which segments exist and what's already declared. Call `intent_schema` if you're unsure which fields are allowed.
2. Work out which intents the request needs. Each one is a reachability intent (a service from one segment to another) or a change to resilience or capacity. Use `tcp/NNNN` or `udp/NNNN` for services, and a unique, descriptive name such as `web-to-app`.
3. Draft the complete new file as YAML and call `check_intent` with it before you edit anything. `check_intent` writes nothing.
4. Read the answer.
   - If `conflicts` is not empty, or an isolation intent fails, the request contradicts an isolation intent. Don't weaken it, remove it, or work around it. Leave that part of the request out of the file, explain which isolation intent it conflicts with and why, and ask the person to decide. Offering alternatives is fine, such as a different segment that isn't isolated, but don't choose one yourself.
   - If `valid` is false, fix the errors and check again.
5. Edit `intent/fabric-intent.yaml` with only the parts that passed. Keep the file's existing order and comments.
6. Run `uv run python -m ibn.validate` and then `uv run python -m ibn.verify --in-memory`. Both run without asking. The second compiles the intent file in memory and verifies the result, so it checks your edit and writes nothing.
7. Summarize in a few lines: what you added, what you left out and why, and what was proven, quoting the evidence from `check_intent`. Remind the person that compiling and deploying are theirs to run: `ibn.compile`, then `ibn.verify`, then `ibn.deploy`.

Never run `ibn.deploy`, `ibn.drift`, or `ibn.remediate`.
