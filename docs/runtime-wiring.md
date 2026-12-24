# runtime wiring

How a skill actually fires in OpenBot, and what Phase 1 wired.

## what makes a skill fire

A skill is only read when four things line up. A missing one leaves it installed and silent (38 of the 60 pstack skills were never loaded by 2026-12-24).

1. **Install** - the body sits at `<seat>/.agents/skills/<name>/SKILL.md`. Source: `Shared\_cursor-plugins\pstack\skills\<name>` for P-Stack leaf skills, `skills/` here for fleet-authored ones. Copies stay identical to source.
2. **Pointer line** - one line in the seat's `AGENTS.md`: a path, never a pasted body. This is the only reliable trigger.
3. **Routine brief** - when a routine wakes the seat, its task text names the skill.
4. **Load check** - a matching job must produce a row in `agent_usage_skill_loads`. A wire-up that never loads is not done.

Cost rule: pointer not payload; the static prompt prefix changes once and stays byte-identical; the body is read on demand.

```mermaid
flowchart LR
  A[AGENTS.md pointer line] --> B[seat starts matching job]
  B --> C[reads .agents/skills/name/SKILL.md]
  C --> D[agent_usage_skill_loads row]
  D --> E{loaded?}
  E -- yes --> F[wired]
  E -- no --> G[fix routing, rerun]
```

## fleet override (in force)

OpenBot developer rules, Fleet Standards v3 and `eve-workforce-kernel` outrank every third-party skill. Sends, posts, deploys, spending and deletions wait for Eve; every merge waits for Eve; session phrases do not waive either rule. P-Stack's `poteto-mode` is **not wired** on any send/merge seat and stays an uninstalled read-only reference.

## Phase 1 seats and pointer lines (2026-12-24)

| seat | skill(s) added | pointer line in AGENTS.md |
| --- | --- | --- |
| Forge | blast-radius | Before you start a non-trivial change, read .agents/skills/blast-radius/SKILL.md. |
| Change Reviewer | blast-radius | Before you approve a diff, read .agents/skills/blast-radius/SKILL.md. |
| Bug Fixer | interrogate, correct | Before you fix a reported failure, read .agents/skills/interrogate/SKILL.md and .agents/skills/correct/SKILL.md. |
| Security Reviewer | correct | Before you review for security, read .agents/skills/correct/SKILL.md. |
| QA Tester | blast-radius, interrogate | Before you pass or fail a release, read .agents/skills/blast-radius/SKILL.md and .agents/skills/interrogate/SKILL.md. |
| PR Shepherd | create-verification-skill | If a repo has no scripted proof, read .agents/skills/create-verification-skill/SKILL.md. |
| Lint Desk | no-prose | Before you write a finding, read .agents/skills/no-prose/SKILL.md. |
| Repair Desk | correct, principle-fix-root-causes | Before you propose a fix, read .agents/skills/correct/SKILL.md and .agents/skills/principle-fix-root-causes/SKILL.md. |

Wiring is done by Dr Eggbot; runtime receipts are collected by Bot Improver.

## evidence / results

Baseline load counts before Phase 1 wiring (DB window 2026-12-21T20:42Z to 2026-12-24T18:37Z; 192 loads fleet-wide). `sha256` is the skill's `SKILL.md` hash, first 12 hex.

| skill | source | sha256 | loads (baseline) | status |
| --- | --- | --- | --- | --- |
| blast-radius | pstack | 995aa236b0c8 | 2 | wired, awaiting receipt |
| interrogate | pstack | ee7af3c8d69a | 1 | wired, awaiting receipt |
| correct | pstack | 751860d7e5d0 | 2 | wired, awaiting receipt |
| no-prose | pstack | 2796d3c517f4 | 2 | wired, awaiting receipt |
| principle-fix-root-causes | pstack | aa0ef56463f8 | 1 | wired, awaiting receipt |
| create-verification-skill | pstack | 106cd3c3edb1 | 0 | wired (conditional), awaiting receipt |

## synthetic demo (reproducible)

Acceptance for one seat, without changing the task:

1. Send the seat one representative matching job (e.g. Change Reviewer: "review this one-file diff").
2. Query the receipt: `sqlite3 openbot.db "select skill,occurred_at from agent_usage_skill_loads where agent_id='<id>' order by occurred_at desc limit 5"`.
3. Pass = a new row for the wired skill after the job; fail = no row, then fix the pointer and rerun.

The metric is a load after a matching job, not a performance or improvement claim.
