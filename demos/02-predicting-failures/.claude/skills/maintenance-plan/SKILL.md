---
description: Turn this week's optic risk ranking into a maintenance plan that follows the change policy and the fabric topology. Use when asked to plan optic replacements or write a maintenance window plan.
argument-hint: <how many optics, default 10>
---

# Plan this week's optic replacements

Plan the top $ARGUMENTS optics from the risk ranking. If no number was given, use 10.

You propose and a person approves. Nothing you write is scheduled or changed on the network.

1. Call `risk_ranking` on the `optics` MCP server with `top` set to the number above.
2. Call `maintenance_policy` and read it closely. The windows, the per-window limit, and the rules all come from there.
3. Call `drain_impact` with every optic id from the ranking. Use its `effect`, `payments_leaf`, and `conflicts` fields, and don't work out topology yourself.
4. Assign every optic to a window so that the policy holds. Check each rule: the limit per window, the optics that mustn't share a window, and any restriction on certain leaves. Put the higher-risk optics in the earlier windows when the rules allow it.
5. Call `drain_impact` again for the optics in each window, and confirm that none of them reports a conflict. If one does, move optics and check again.
6. Write `plans/maintenance-window.md` with:
   - A title, the date the ranking was made, and a line saying the plan is a proposal that a person must approve before anything is scheduled.
   - One table with the columns window, optic, device and port, what's affected, risk reasons, and rollback.
   - A short "Conflicts resolved" section that names each group of optics that couldn't share a window and says where you put them.
   - A "Needs approval" section that repeats, in plain words, that a person must approve the plan.
7. For each optic's rollback, write a concrete step such as reinserting the original optic and cleaning the connector, and say what to check afterwards, such as the link coming back up and the power readings returning to normal.

Never invent data. Every score, reason, port, and effect must come from a tool result. If a tool fails or a fact is missing, say so in the plan instead of filling the gap. After writing the file, give a short summary in the chat: how many optics per window, and which conflicts you resolved.
