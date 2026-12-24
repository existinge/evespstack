# skill manifest

One reconciled inventory of what this pack holds and what it wires. No fresh library, no inflated count: every row already exists on disk.

## fleet-authored skills (`skills/`)

Written for Eve's fleet; source of truth is this repository.

| skill | trigger | seats | sha256 (12) |
| --- | --- | --- | --- |
| design-openbot-agent | build or copy an OpenBot agent | Dr Eggbot, EveCOS | 6bb8c7ec8a45 |
| eve-workforce-kernel | coordinate the fleet: ledgers, governor, handoff, bridge | all seats (v5 pointer) | 2d098757c438 |
| tracer-coach | capture kernel receipts as evidence, test one coaching change | Bot Improver (experimental) | new, this branch |
| signal-to-voice-content-flow | public posts and voice notes into verified drafts | CMO, Writer | b72c42662b88 |
| asset-licence-provenance | prove an asset's licence, or block it | Asset Producer | a93b13cbff2d |
| earn-schedule-design | reward/earn schedule with numbers | Progression Owner | cdbc3ea0c10f |
| korean-japanese-correctness | review KO/JA learner-facing text | Language Editor | 7203a9d5b442 |
| mobile-webgl-perf | measure and fix WebGL on a mid-range phone | Mobile Craft | 647a01ae011d |

## wired P-Stack leaf skills

Lauren Tan's P-Stack, MIT, read-only vendor mirror. Pulled by path; never copied into another repository's tree. Phase-1 wiring only.

| skill | trigger | seat(s) | sha256 (12) |
| --- | --- | --- | --- |
| blast-radius | when a change may break beyond the diff | Forge, Change Reviewer, QA Tester | 995aa236b0c8 |
| interrogate | before an adversarial or multi-model review | Bug Fixer, QA Tester | ee7af3c8d69a |
| correct | when a mistake repeats in the repo | Bug Fixer, Security Reviewer, Repair Desk | 751860d7e5d0 |
| no-prose | when agent-facing prose should be structure | Lint Desk | 2796d3c517f4 |
| principle-fix-root-causes | when debugging, to trace to the first wrong state | Repair Desk | aa0ef56463f8 |
| create-verification-skill | when a repo has no scripted proof of behaviour | PR Shepherd (conditional) | 106cd3c3edb1 |
| maintain-verification-skill | on a periodic pass over the verification skill | PR Shepherd (conditional) | 38553f39e53f |

## deliberately not wired

- **`poteto-mode`** - autonomy and auto-merge rules conflict with the fleet override (Sr. E ruling 2026-12-24). Read-only reference only.
- The **formal-verification family** - wired only where a repo already has such a proof; none does today. `maintain-verification-skill` is wired conditionally on PR Shepherd.

## attribution

- P-Stack skills are Lauren Tan's upstream work (MIT), mirrored read-only; the manifest preserves this and never relabels them.
- Skills under `skills/` are Eve's fleet-authored additions.
- Reconciled duplicates: the `eve-workforce-kernel` 24-copy drift was collapsed live on 2026-12-22 (pointer stub, zero webhook URLs). No duplicate bodies remain in this pack.
