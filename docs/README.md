# evespstack docs

evespstack is our workspace packaged like a plugin. This is the short guide.

## layout

```text
evespstack/
  plugin.json             plugin metadata (agent-plugins.org schema)
  .cursor-plugin/         Cursor adapter metadata
  skills/                 one folder per skill, each a single SKILL.md
  agents/                 the agent roster we run
  docs/                   this guide, runtime-wiring.md, skill-manifest.md
  assets/                 logo and other static files
```

## add a skill

1. Create `skills/<name>/SKILL.md`.
2. Start it with front matter: a `name` and a one-sentence `description` that says when to use it.
3. Keep it generic and free of personal data; secrets and personal details never belong in a skill.
4. Add a row to the skills table in the top-level `README.md`.

## add or change an agent

The agents in `agents/` describe the seats we run. Keep each one to one job, one voice and explicit anti-jobs, matching the design rules in the `design-openbot-agent` skill.

## versioning

Bump `version` in both `plugin.json` and `.cursor-plugin/plugin.json` together, and say what changed in the commit message. A change is a draft until the cited proof that shows it works is attached.
