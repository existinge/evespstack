# runtime wiring

How a skill fires in OpenBot, and what Phase 1 wired. Every modified seat carries a load receipt.

## what makes a skill fire

Four things line up; a missing one leaves the skill installed and silent.

1. **Install** - body at `<seat>/.agents/skills/<name>/SKILL.md`, from the shared pstack mirror or `skills/`.
2. **Pointer line** - one path line in the seat's `AGENTS.md`. The only reliable trigger.
3. **Routine brief** - a routine's task text names the skill.
4. **Load check** - the matching job must produce a row in `agent_usage_skill_loads`.

Pointer not payload; the body is read on demand.

```mermaid
flowchart LR
  A[pointer] --> B[matching job] --> C[reads SKILL.md] --> D[agent_usage_skill_loads row]
```

## fleet override (in force)

OpenBot developer rules, Fleet Standards v3 and `eve-workforce-kernel` outrank every third-party skill. Sends, posts, deploys, spending, deletions and merges wait for Eve. `poteto-mode` is **not wired**; read-only reference.

## Phase 1 seats and pointer lines (2026-12-24)

| seat | Phase-1 skills (approved) | pointer line in AGENTS.md |
| --- | --- | --- |
| Forge | blast-radius (carried) | - **blast-radius** - when a change may break beyond the diff: read `.agents/skills/blast-radius/SKILL.md` |
| Change Reviewer | blast-radius (carried) | - **blast-radius** - when a change may break beyond the diff: read `.agents/skills/blast-radius/SKILL.md` |
| Bug Fixer | interrogate, correct | - **interrogate** - before an adversarial or multi-model review: read `.agents/skills/interrogate/SKILL.md`<br>- **correct** - when a mistake repeats in the repo: read `.agents/skills/correct/SKILL.md` |
| Security Reviewer | correct | - **correct** - when a mistake repeats in the repo: read `.agents/skills/correct/SKILL.md` |
| QA Tester | blast-radius, interrogate | - **blast-radius** - when a change may break beyond the diff: read `.agents/skills/blast-radius/SKILL.md`<br>- **interrogate** - before an adversarial or multi-model review: read `.agents/skills/interrogate/SKILL.md` |
| PR Shepherd | create-verification-skill (carried); maintain-verification-skill (conditional) | - **create-verification-skill** - when a repo has no scripted proof of behaviour: read `.agents/skills/create-verification-skill/SKILL.md`<br>- **maintain-verification-skill** - on a periodic pass over the verification skill (conditional): read `.agents/skills/maintain-verification-skill/SKILL.md` |
| Lint Desk | no-prose | - **no-prose** - when agent-facing prose should be structure: read `.agents/skills/no-prose/SKILL.md` |
| Repair Desk | correct, principle-fix-root-causes | - **correct** - when a mistake repeats in the repo: read `.agents/skills/correct/SKILL.md`<br>- **principle-fix-root-causes** - when debugging, to trace to the first wrong state: read `.agents/skills/principle-fix-root-causes/SKILL.md` |

Wiring by Dr Eggbot; receipts by Bot Improver.

## evidence / results

One synthetic job per seat (no repo change, no external action); all eight produced a real load row. UTC 2026-12-24.

| skill | source | sha256 | seat (receipt, UTC) |
| --- | --- | --- | --- |
| blast-radius | pstack | 995aa236b0c8 | Forge 18:40:43; Change Reviewer 18:40:39; QA Tester 18:40:40 |
| interrogate | pstack | ee7af3c8d69a | Bug Fixer 18:40:39; QA Tester 18:40:40 |
| correct | pstack | 751860d7e5d0 | Bug Fixer 18:40:39; Security Reviewer 18:42:20; Repair Desk 18:40:44 |
| no-prose | pstack | 2796d3c517f4 | Lint Desk 18:40:40 |
| principle-fix-root-causes | pstack | aa0ef56463f8 | Repair Desk 18:40:44 |
| create-verification-skill | pstack | 106cd3c3edb1 | PR Shepherd 18:40:38 |

8 of 8 modified seats loaded a wired skill. `maintain-verification-skill` is conditional on PR Shepherd and has no receipt. The formal-verification family is out of scope.

## synthetic demo (reproducible)

Send the seat one matching job, then query `agent_usage_skill_loads` for a new row for the wired skill. Fail = no row, then fix the pointer and rerun. The metric is a load after a matching job, not a performance claim.
