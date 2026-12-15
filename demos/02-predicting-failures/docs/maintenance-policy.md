# Optic Replacement Policy

This policy applies to planned optic swaps in the three data center sites. It was written by the network operations team.

## Windows

Planned swaps happen in these windows during the week of Monday 2 November 2026. Each window runs from 22:00 UTC on the day to 02:00 UTC the next morning.

| Window | Day | Time (UTC) |
|--------|-----|------------|
| 1 | Tuesday 3 November | 22:00 to 02:00 |
| 2 | Wednesday 4 November | 22:00 to 02:00 |
| 3 | Thursday 5 November | 22:00 to 02:00 |

## Rules

1. Do at most 4 swaps in one window.
2. Never swap two optics in the same window if, together, they would take down both uplinks of a leaf or both links of a dual-homed server.
3. Optics on the payments leaves (leaf5 and leaf6 at every site) are swapped only in the Tuesday window, because the payments team is on call that night.
4. Every swap needs a rollback step. Write the step down before the window opens.

## Approval

A person on the network operations team approves the plan before anything is scheduled. A proposed plan is not a change request.
