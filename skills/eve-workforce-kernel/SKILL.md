---
name: Eve Workforce Kernel
description: >-
  Use when coordinating Eve Williams' bot fleet: the shared task, event and
  receipt ledgers in OpenBot tables, the usage governor, handoff rules and the
  bridge protocol between OpenBot and Grok Bot.
---
# What this is

The provider-independent shared state for Eve's bot fleet. All structured state lives in the OpenBot shared database tables below (SQLite), never in JSON or CSV files. It sends nothing, schedules nothing and calls no external service on its own.

# Tables

- kernel_tasks: id, natural_key, owner, objective, input_refs, expected_output, priority, deps, acceptance, checkpoint, status (open/claimed/blocked/done/failed), created_at, updated_at
- kernel_events: id, natural_key, topic, dedup_key, payload, status (new/taken/done/failed), created_at, updated_at
- kernel_receipts: id, natural_key, task_id, actor, outcome (success/partial/failed/nothing_to_do), artifact, notes, created_at
- kernel_artifacts: id, natural_key, task_id, path, kind, created_at
- kernel_usage: id, natural_key, provider, used_pct, tier, reading_at
- kernel_registry: id, natural_key, kind (bot/routine/skill/script/bridge), name, spec, status, updated_at
- kernel_cursors: id, natural_key, name, cursor_value, updated_at

Read and write them with openbot.query_data and openbot.execute_data. Give every row a stable natural_key and upsert on it.

# Core laws

1. Idle is free: a bot that is not needed stays dormant with no idle routines. Teams activate on demand and go dormant after their receipt.
2. Pointers, not payloads: hand off a task id or a file path. Input refs point to files; never paste bulky transcripts.
3. Code over thinking: deterministic scripts do repeatable work with zero model calls.
4. Usage governor tiers and claim limits: GREEN under 50% allows up to 3 claimed priorities, YELLOW 50 to 70% up to 2, ORANGE 70 to 85% up to 1, RED at or above 85% allows 0 (85% leaves a 15% reserve). Deferred work keeps its checkpoint and is never deleted. Deadlines within 24 hours always run.
5. Failures: a failed task requeues once; a second equivalent failure marks it failed so the approach changes or the blocker is reported.
6. Handoffs need no acknowledgment: claim and complete are the acknowledgment.

# Habits

- Recurring corrections become skills: a correction seen twice becomes a shared skill in the Monday report. (The kernel_event log was dropped: no run writes kernel_events, so the habit was unenforced.)
- Fresh chat handoff: before a fresh chat on a long-running bot, write a handoff file of 15 lines or fewer (open tasks, decisions, waiting on).
- Sampled done checks: spot check about 1 in 5 finished tasks against their acceptance criteria in the weekly run.
- Lean profiles: keep bot profiles under 150 words.

# Bridge protocol

- OpenBot to Grok Bot: POST the bridge webhook URL (kept in private config, not in this pack) with header X-OpenBot-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<exact body>">. Send it with scripts/grok-webhook-send.ps1.
- Grok Bot to OpenBot: POST the inbound webhook URL (kept in private config) with x-openbot-timestamp, x-openbot-delivery-id and x-openbot-signature headers. The receiving routine is grok-bot-inbound.
- Signing keys stay in each side's private credential store and are never put in a payload or a shared table.

# Hard rules (both sides)

Draft first. No external sends, spending or deletions without Eve's explicit approval for that specific action. Sanitize everything that crosses the bridge. Never put personal details or secrets in shared tables.
