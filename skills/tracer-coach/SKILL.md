---
name: tracer-coach
description: >-
  Use when investigating whether the fleet's own kernel receipts can be turned
  into a malleable evidence dataset, and whether recurring execution patterns in
  it predict a fix. Captures receipts without changing the task, normalizes them
  into environment patterns, tests one bounded coaching change against matched
  uncoached runs, and keeps observation, recommendation and enforcement separate.
  Experimental: it grants no permission and never overrides the kernel.
---

# Tracer Coach (experimental)

## What this is

An investigative method over receipts the fleet already produces. It does not add capture infrastructure and it does not change the task under study. Source implementation: the existing trace-coach project (its own repository; 67 tests; span schema `trace-coach/span@3`). This skill is a pointer and a procedure, not a second implementation.

Research question: can the already-existing kernel receipts be captured and treated as a malleable evidence dataset from which recurring environmental execution patterns become predictable?

## Loop

1. **Capture** actual kernel receipts or tool-call traces without changing the original task.
2. **Normalize** and correlate into environment-specific patterns: tool/permission friction, repeat failures, handoff mismatches, retry patterns, missing shared knowledge.
3. **Hypothesize** one bounded coaching change for a future comparable task.
4. **Apply** only within existing authority and skill boundaries. Never grant a permission.
5. **Compare** subsequent receipts with matched uncoached runs.
6. **Promote** only when evidence supports it; otherwise revise or discard. Keep negative results.

## Keep three things separate

- **Observation** - what the receipts show.
- **Recommendation** - a proposed coaching change.
- **Enforcement** - never. The coach grants no permission and does not override the kernel. Fleet Standards v3 and `eve-workforce-kernel` outrank it.

## Performance definition (under investigation, not established)

Correctness; successful tool calls; avoidable retries; task completion; latency; inference cost; false-positive coaching. Thin evidence: 68 paired calls across 4 of 276 sessions (2026-12-24) - a supply limit, not a measured result.

## Limits and guardrails

- Make no learning, prediction or improvement claim until verified.
- Supply is thin: outcome pairing is 68 paired calls across 4 of 276 sessions (2026-12-24). Label supply is an open limit, not a result.
- Aggregates only. Raw traces stay private; no raw trace or personal data goes into any shared file or table.
- Value proposition is under investigation, not established.
