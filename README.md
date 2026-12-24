# evespstack

Our workspace, packaged like pstack: the skills, the agent roster and the runtime rules we actually use, in one versioned, reviewable place.

Built with AI agents. Eve Williams directs the build; the agents write the code.

## what pstack is, and what this is

[P-Stack](https://github.com/poteto/pstack) is Lauren Tan's open (MIT) set of agent skills: a working style, playbooks and narrow principle skills. evespstack is **Eve's adaptation**, not a copy: our own skills and roster, plus a few P-Stack **leaf skills** wired into matching seats. Third-party skills are never copied in; they stay in their own repository and are pulled by path. P-Stack's `poteto-mode` is deliberately **not wired** (its autonomy and auto-merge rules conflict with the fleet override, see [docs/runtime-wiring.md](docs/runtime-wiring.md)).

## install

evespstack is a pstack-layout plugin: a root `plugin.json` plus a `.cursor-plugin/plugin.json` pointing at `skills/` and `agents/`. Install it from this repository and point your harness at `skills/` and `agents/`.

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

[tools/verification-gate](tools/verification-gate/README.md) fails a change unless it carries a `PASS` receipt for its exact commit SHA, with cited proof checked against that revision. `.github/workflows/verify-gate.yml` runs it on every pull request; the local hook is `tools/verification-gate/hooks/pre-push`. The formal part vendors a pinned pstack `statechart` copy under `tools/verification-gate/formal/tool/statechart`; the runner refuses any other copy. That is a pinned tool, not a skill.

## tracer coach (experimental)

[tracer-coach](skills/tracer-coach/SKILL.md) reads kernel receipts that already exist, normalizes them into environment patterns, and tests one bounded coaching change against matched uncoached runs. It grants no permission and never overrides the kernel. Value is under investigation; it makes no improvement claim.

## keeping it honest

Every skill is one `SKILL.md` with `name` and `description` front matter. Third-party skills are pulled by path, never copied in. A change is a draft until the evidence that shows it works is attached.

## licence

MIT. See [LICENSE](LICENSE).
