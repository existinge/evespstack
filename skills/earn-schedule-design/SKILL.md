---
name: earn-schedule-design
description: Design and sanity-check a reward or earn schedule for a collectible or learning product, with numbers instead of vibes. Use when deciding what a user earns, in what order, how fast the first reward arrives, or when a schedule has a dead spot, a difficulty cliff or runaway inflation.
---

# Earn schedule design

The schedule is a pacing curve, not a list of rewards. The job is to keep the next reward visibly within reach without cheapening the one after it.

## Procedure

1. **Write the curve as numbers before choosing rewards.** For each step k: what the user does, how long it takes (minutes), how many actions, and what is earned. Build the table for the first hour, then the first day, then the first week. If you cannot fill a cell, that is a gap to close, not a detail to skip.

2. **Grade the four paces** and name the fix for each:
   - **First reward** — must land inside the first session, target 60 to 180 seconds of real use, before any tutorial wall. Later than that is the most expensive failure in the schedule.
   - **Second reward** — should arrive close behind the first, roughly 2 to 4 times later, to prove the loop repeats rather than being a one-off gift.
   - **Steady state** — the interval between rewards after the third should grow slowly, and never double step to step without a visible reason. A flat interval reads as a treadmill; a doubling reads as a wall.
   - **Dead spots** — any stretch longer than 1.5x the surrounding interval with nothing earned is a drop-off risk; fill it with a smaller tier rather than shortening the big one.

3. **Check the value ladder, not only the timing.** Rank the rewards by perceived value and make sure the ladder is monotonic: a later reward must not read as cheaper than an earlier one. Cheap-looking late rewards are the classic inflation bug. Watch three specific failures:
   - **Currency inflation** — earned spend soars while reward value stays flat, so nothing feels worth it;
   - **Rarity collapse** — the "rare" tier becomes common within a week, which retroactively cheapens every earlier earn;
   - **Effort inversion** — a later task is easier than an earlier one for the same reward, which teaches players to skip.

4. **Tie every reward to the action the product actually wants repeated.** The earn should be the product's core use, not a side chore. If a reward is earned by something other than the core loop, either the loop is wrong or the reward belongs elsewhere.

5. **State the retention assumption and its test.** For each pace claim, name what would falsify it: e.g. "if fewer than X% reach the second reward in session one, the first step is too long". A schedule with no falsifiable claim is decoration.

6. **Do a dry run by hand.** Walk one imaginary user through the first 30 minutes, step by step, with timestamps. Any moment where you cannot say what they are doing next is a dead spot.

## Output

```text
step  k   action            minutes   cumulative   earns            tier
```

Then: the pacing verdict per pace above, the value ladder as a ranking with any inversion named, the dead spots with the proposed fill, and the retention claim with its falsifying threshold. Flag every number that is an estimate rather than measured.

## Rules

- No reward without a named action and a number of minutes.
- Do not fix a pacing hole by making an existing reward cheaper; add a step.
- Keep the schedule legible to the player: a rule they cannot predict reads as randomness.
- If the schedule needs a number you do not have (real playtime, drop-off rate), say so and design the schedule to be measured, rather than inventing the number.
