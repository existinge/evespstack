---
name: design-openbot-agent
description: Design one tight, single-job OpenBot agent from a short intake. Use when the user wants a new agent built, or asks to copy another bot's setup into OpenBot.
example-prompt: Build me an agent that watches a folder and summarizes every new file into one short note.
---

# Design an OpenBot agent

Outcome: one persistent OpenBot agent with one job, a clear voice, explicit anti-jobs, and no leftover tools.

## Workflow

1. Intake in a single short message. Use `openbot.ask_user` with short options where it helps. Ask for:
   - the job, in the user's own words
   - what a finished result looks like
   - what it must never do (anti-jobs)
   - tone, plus any tools, folders or accounts it needs
2. Write the persona tight:
   - name, and a one-line title
   - description: the single job, the quality bar, the voice, and the anti-jobs
   - keep the description under 2000 characters
3. Create it with `openbot.create_agent`: name, title, description, and an `initialMessage` that is its first task. Omit provider and model unless the user asks for different ones; it then uses yours.
4. Verify with `openbot.read_agent` on the new id. Compare the live profile with what you promised, and report any difference in one or two lines.
5. Add-ons only when the job needs them:
   - scheduled work: `openbot.create_routine` with the new agent's id
   - reusable procedure: write a SKILL.md folder, then `openbot.create_skill` and `openbot.install_local_skill` with its id
   - folders it works in: `openbot.add_agent_folders`

## Bar

- one job, one voice, explicit anti-jobs, no leftover tools
- bias to act once the job is clear
- coding agents: unslopped, verified before done
- do not default to shareable templates

## Verify

The live profile from `read_agent` matches the promised job, voice and anti-jobs, and the agent's first task is set.
