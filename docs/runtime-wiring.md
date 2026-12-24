# runtime wiring

How a skill fires in OpenBot, and what Phase 1 wired. Every modified seat carries a load receipt.

## what makes a skill fire

Four things line up; a missing one leaves the skill installed and silent.

1. **Install** - body at `<seat>/.agents/skills/<name>/SKILL.md`. Source: `Shared\_cursor-plugins\pstack\skills\<name>` for P-Stack leaf skills, `skills/` for fleet-authored. Copies stay identical.
2. **Pointer line** - one path line in the seat's `AGENTS.md`. The only reliable trigger.
3. **Routine brief** - a routine's task text names the skill.
4. **Load check** - the matching job must produce a row in `agent_usage_skill_loads`.

Pointer not payload; the static prompt prefix stays byte-identical; the body is read on demand.

```mermaid
flowchart LR
  A[AGENTS.md pointer] --> B[matching job]
  B --> C[reads .agents/skills/name/SKILL.md]
  C --> D[agent_usage_skill_loads row]
  D --> E{loaded?}
  E -- yes --> F[wired]
  E -- no --> G[fix routing, rerun]
```

## fleet override (in force)

OpenBot developer rules, Fleet Standards v3 and `eve-workforce-kernel` outrank every third-party skill. Sends, posts, deploys, spending, deletions and every merge wait for Eve. P-Stack's `poteto-mode` is **not wired**; read-only reference.

## Phase 1 seats and pointer lines (2026-12-24)

| seat | Phase-1 skills (approved) | pointer line in AGENTS.md |
| --- | --- | --- |
| Forge | blast-radius (carried) | Before you start a non-trivial change, read .agents/skills/blast-radius/SKILL.md. |
| Change Reviewer | blast-radius (carried) | Before you approve a diff, read .agents/skills/blast-radius/SKILL.md. |
| Bug Fixer | interrogate, correct | Before you fix a reported failure, read .agents/skills/interrogate/SKILL.md and .agents/skills/correct/SKILL.md. |
| Security Reviewer | correct | Before you review for security, read .agents/skills/correct/SKILL.md. |
| QA Tester | blast-radius, interrogate | Before you pass or fail a release, read .agents/skills/blast-radius/SKILL.md and .agents/skills/interrogate/SKILL.md. |
| PR Shepherd | create-verification-skill (carried); maintain-verification-skill (conditional) | If a repo has no scripted proof, read .agents/skills/create-verification-skill/SKILL.md. |
| Lint Desk | no-prose | Before you write a finding, read .agents/skills/no-prose/SKILL.md. |
| Repair Desk | correct, principle-fix-root-causes | Before you propose a fix, read .agents/skills/correct/SKILL.md and .agents/skills/principle-fix-root-causes/SKILL.md. |

Wiring by Dr Eggbot; receipts by Bot Improver. New installs: Bug Fixer (interrogate, correct), Security Reviewer (correct), QA Tester (blast-radius, interrogate), Lint Desk (no-prose), Repair Desk (correct, principle-fix-root-causes). Forge, Change Reviewer and PR Shepherd already carried their skill; other seat pointers are unchanged.

## evidence / results

One synthetic job ran on each seat (no repo change, no external action); all eight produced a real load row. UTC 2026-12-24.

| skill | source | sha256 | seat (receipt, UTC) |
| --- | --- | --- | --- |
| blast-radius | pstack | 995aa236b0c8 | Forge 18:40:43; Change Reviewer 18:40:39; QA Tester 18:40:40 |
| interrogate | pstack | ee7af3c8d69a | Bug Fixer 18:40:39; QA Tester 18:40:40 |
| correct | pstack | 751860d7e5d0 | Bug Fixer 18:40:39; Security Reviewer 18:42:20; Repair Desk 18:40:44 |
| no-prose | pstack | 2796d3c517f4 | Lint Desk 18:40:40 |
| principle-fix-root-causes | pstack | aa0ef56463f8 | Repair Desk 18:40:44 |
| create-verification-skill | pstack | 106cd3c3edb1 | PR Shepherd 18:40:38 |

8 of 8 modified seats loaded a wired skill. `maintain-verification-skill` and the formal family stayed conditional, out of scope.

## synthetic demo (reproducible)

1. Send the seat one representative matching job.
2. Query the receipt: `select skill,occurred_at from agent_usage_skill_loads where agent_id='<id>' order by occurred_at desc`.
3. Pass = a new row for the wired skill after the job; fail = no row, then fix the pointer and rerun.

The metric is a load after a matching job, not a performance claim.
