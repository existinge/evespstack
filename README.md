# evespstack

Our workspace, packaged like pstack.

evespstack is the set of skills and the agent roster we actually use every day, kept in one place so it can be versioned, reviewed and installed as a unit. It is a clone of our working stack, not a copy of someone else's: our skills, our agents, our rules.

Built with AI agents. Eve Williams directs the build; the agents write the code.

## install

evespstack is a plugin in the pstack layout: a root `plugin.json` plus a `.cursor-plugin/plugin.json` that points at `skills/` and `agents/`.

```bash
/add-plugin evespstack
```

Until it has a marketplace listing, install it from this repository directly and point your harness at `skills/` and `agents/`.

## what is in it

### skills

| skill | what it is for |
|---|---|
| [design-openbot-agent](skills/design-openbot-agent/SKILL.md) | design one tight, single-job OpenBot agent from a short intake |
| [eve-workforce-kernel](skills/eve-workforce-kernel/SKILL.md) | coordinate the fleet: shared ledgers, the usage governor, handoff and bridge rules |
| [signal-to-voice-content-flow](skills/signal-to-voice-content-flow/SKILL.md) | turn public posts and voice notes into original, verified, voice-matched drafts |
| [asset-licence-provenance](skills/asset-licence-provenance/SKILL.md) | prove every asset has a licence that permits its use, or block it |
| [earn-schedule-design](skills/earn-schedule-design/SKILL.md) | design a reward or earn schedule with numbers instead of vibes |
| [korean-japanese-correctness](skills/korean-japanese-correctness/SKILL.md) | review Korean and Japanese learner-facing text for correctness and naturalness |
| [mobile-webgl-perf](skills/mobile-webgl-perf/SKILL.md) | measure and fix WebGL performance on a mid-range phone |

### agents

The agents we run in OpenBot, listed in [agents/README.md](agents/README.md). Each has one job, one voice and explicit anti-jobs.

## how it is kept honest

- Every skill is a single `SKILL.md` with a `name` and a `description` in its front matter.
- Nothing here is built that is already free or usable elsewhere; third-party skills stay in their own repositories and are pulled by lock file, never copied in.
- Changes to evespstack follow the same cited-proof rule as the rest of the workspace: a change is a draft until the evidence that shows it works is attached.

## licence

MIT. See [LICENSE](LICENSE).
