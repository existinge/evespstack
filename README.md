# evespstack

Eve's own skills, agent roster and runtime rules, in one versioned, reviewable place, packaged in the pstack plugin layout and vendoring one pinned pstack tool (MIT, by Lauren Tan).

Built with AI agents. Eve Williams directs the build; the agents write the code.

## what pstack is, and what this is

evespstack is **Eve's own skills and agent roster**. It is not pstack and not a fork. A few P-Stack leaf skills (Lauren Tan's open, MIT work) are wired into matching seats by path; one pinned P-Stack tool is vendored, with its notice in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). `poteto-mode` is deliberately **not wired** (its autonomy and auto-merge rules conflict with the fleet override, see [docs/runtime-wiring.md](docs/runtime-wiring.md)).

## install

A pstack-layout plugin: a root `plugin.json` plus a `.cursor-plugin/plugin.json` pointing at `skills/` and `agents/`. Install from this repository and point your harness at `skills/` and `agents/`.

## skills

| skill | what it is for |
| --- | --- |
| [design-openbot-agent](skills/design-openbot-agent/SKILL.md) | design one tight, single-job OpenBot agent from a short intake |
| [eve-workforce-kernel](skills/eve-workforce-kernel/SKILL.md) | coordinate the fleet: shared ledgers, usage governor, handoff and bridge rules |
| [tracer-coach](skills/tracer-coach/SKILL.md) | capture kernel receipts as evidence, find recurring execution patterns, test one bounded coaching change (experimental) |
| [signal-to-voice-content-flow](skills/signal-to-voice-content-flow/SKILL.md) | turn public posts and voice notes into original, verified, voice-matched drafts |
| [asset-licence-provenance](skills/asset-licence-provenance/SKILL.md) | prove every asset has a licence that permits its use, or block it |
| [earn-schedule-design](skills/earn-schedule-design/SKILL.md) | design a reward or earn schedule with numbers instead of vibes |
| [korean-japanese-correctness](skills/korean-japanese-correctness/SKILL.md) | review Korean and Japanese learner-facing text for correctness and naturalness |
| [mobile-webgl-perf](skills/mobile-webgl-perf/SKILL.md) | measure and fix WebGL performance on a mid-range phone |

## agents

The OpenBot seats we run, in [agents/README.md](agents/README.md). Each has one job, one voice and explicit anti-jobs.

## how a runtime skill fires

Four things line up: the skill is installed at a seat's `.agents/skills/<name>/SKILL.md`; the seat carries one **pointer line** in `AGENTS.md`; a routine brief names the skill; and the read shows as a row in `agent_usage_skill_loads`. The pointer is a path, never a pasted body, so the static prompt prefix stays byte-identical. Phase-1 seats and exact pointer lines: [docs/runtime-wiring.md](docs/runtime-wiring.md). Reconciled inventory with source hashes: [docs/skill-manifest.md](docs/skill-manifest.md).

## what verification enforces

[tools/verification-gate](tools/verification-gate/README.md) fails a change unless it carries a `PASS` receipt for its exact commit SHA, with cited proof checked against that revision. `.github/workflows/verify-gate.yml` runs it on every pull request; the local hook is `tools/verification-gate/hooks/pre-push`. The formal part vendors a pinned pstack `statechart` copy that the runner refuses to swap.

## tracer coach (experimental)

[tracer-coach](skills/tracer-coach/SKILL.md) reads kernel receipts that already exist, normalizes them into environment patterns, and tests one bounded coaching change against matched uncoached runs. It grants no permission and never overrides the kernel. Value is under investigation; no improvement claim.

## keeping it honest

Every skill is one `SKILL.md` with `name` and `description` front matter. Third-party skills are pulled by path, never copied in. A change is a draft until the evidence that shows it works is attached.

## licence

MIT, Copyright (c) 2026 Eve Williams. See [LICENSE](LICENSE). The vendored pstack `statechart` tool is MIT, Copyright (c) 2026 Lauren Tan; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
