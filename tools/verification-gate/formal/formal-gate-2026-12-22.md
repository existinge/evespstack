# The gate's rule verified live: TLA+/TLC + Lean 4 (hardened, 2026-12-22)

**One line:** the gate's rule is a live, fail-closed check. TLC proves the honest
model holds (exit 0), TLC catches four broken models with the rule named (exit 1),
and a Lean 4 proof of the core rule closes with no `sorry` and no axioms (exit 0);
one runner runs all five checks, its own self-tests prove it fails closed, and the
runner is wired into CI (from the trusted base) and the pre-push hook.

## What the model captures (the gate's real rule)

A receipt (verdict) is bound to an **exact commit SHA** and the **tracked-tree
hash** it inspected. A change may land only when:

- a **PASS receipt matches the head** on both the SHA and the tree hash
  (`VerifiedOnlyIfReceiptMatches`);
- **no FAIL receipt is bound to the head SHA** (`FailedNeverMerges`);
- an **edit, a SHA-only move, or a tree-only move** leaves an earlier PASS
  **stale**, so it cannot land until the change is re-verified (`StaleBlocks`);
- the model never deadlocks (`NoDeadlock`).

## Files

| File | Role |
| --- | --- |
| `gate.tla`, `gate.cfg` | honest model + config (all rules hold); FAILs are an append-only set of SHAs (`failed_shas`), so a re-visited SHA stays blocked |
| `gate_broken.tla`, `gate_broken.cfg` | binding + FAIL guards removed from `Merge` |
| `gate_broken_sha.tla`, `gate_broken_sha.cfg` | only the SHA check dropped, so `EditSha` (SHA moves, tree stays) is the witness |
| `gate_broken_tree.tla`, `gate_broken_tree.cfg` | only the tree check dropped, so `EditTree` (tree moves, SHA stays) is the witness |
| `Gate.lean` | Lean 4 proof: FAILs keyed by (repo, SHA) in an append-only list; merged implies matching PASS and no FAIL for the change's own (repo, SHA) |
| `gate.view.ts` | plain-English state and arrow labels for all models |
| `run_formal.ps1` | one runner: 4 TLC checks + Lean; PASS/FAIL per step; non-zero if any expectation fails; stages the Lean file into an empty temp dir before compiling it |
| `tests/runner_selftest.ps1`, `tests/fixtures/` | prove the runner fails closed |
| `tool/statechart/` | the VENDORED pstack statechart skill the runner is pinned to |
| `.toolchain/lean-4.34.1-windows/` | the pinned Lean install (git-ignored) |

## Toolchain (installed and used)

- **Lean 4.34.1** (`lean-4.34.1-windows`, commit `5045d00`).
- **TLC2 2.19** (tla2tools 1.7.4) on **Eclipse Adoptium 25.0.5.1**.
- **Node v24.24.0**, **mise 2026.12.15**.
- Reused, not rebuilt: the vendored pstack `statechart` skill.

## Commands and output

### The runner (all five checks)

```powershell
pwsh -NoProfile -File C:\Users\exist\OpenBot\Shared\projects\verification-gate\formal\run_formal.ps1
```

```text
[PASS] TLC honest model holds (exit 0, all rules)
        exit 0; holds TypeOK, VerifiedOnlyIfReceiptMatches, FailedNeverMerges, StaleBlocks, NoDeadlock; breaks none
[PASS] TLC broken model caught (exit 1, binding + FAIL removed)
        exit 1; holds TypeOK, NoDeadlock; breaks VerifiedOnlyIfReceiptMatches, FailedNeverMerges, StaleBlocks
[PASS] TLC SHA-only staleness caught (exit 1)
        exit 1; holds TypeOK, FailedNeverMerges, NoDeadlock; breaks VerifiedOnlyIfReceiptMatches, StaleBlocks
[PASS] TLC tree-only staleness caught (exit 1)
        exit 1; holds TypeOK, FailedNeverMerges, NoDeadlock; breaks VerifiedOnlyIfReceiptMatches, StaleBlocks
[PASS] Lean proof closes (exit 0, no sorry, no axioms)
        exit 0; closed proof

run_formal: all formal checks PASS
```

`gate_broken_sha` bug path: Draft -> verification passes -> **the commit SHA moves
after verification** -> merge on a stale or mismatched PASS.
`gate_broken_tree` bug path: Draft -> verification passes -> **the tree hash
changes after verification** -> merge on a stale or mismatched PASS.

### The runner self-tests (fail closed)

```powershell
pwsh -NoProfile -File C:\Users\exist\OpenBot\Shared\projects\verification-gate\formal\tests\runner_selftest.ps1
```

```text
[PASS] clean run passes (exit 0, expected 0)
[PASS] honest config with invariants deleted fails (exit 1, expected 1)
[PASS] broken model that breaks only TypeOK fails (exit 1, expected 1)
[PASS] SHA check with a broader broken model fails (exit 1, expected 1)
[PASS] clean spec root passes (exit 0, expected 0)
[PASS] neighbouring lakefile was not executed (exit 0, expected 0)
[PASS] broken spec root is caught (exit 1, expected 1)
[PASS] broken spec-root Lean is caught (exit 1, expected 1)
[PASS] fake STATECHART is refused (exit 1, expected 1)
[PASS] clean run still passes (exit 0, expected 0)
runner_selftest: all fail-closed checks PASS
```

## SRE's probes: before -> after

| # | Probe | Before | After |
| --- | --- | --- | --- |
| A1a | honest config with the gate invariants deleted | PASS exit 0 | FAIL exit 1 (`config omits ...`) |
| A1b | broken model that breaks only TypeOK, printing the three names | PASS exit 0 | FAIL exit 1 (`not breaking: ...`) |
| A2 | fake `STATECHART` that prints the right strings | PASS exit 0 | FAIL exit 1 (`STATECHART ... not the vendored copy`) |
| B3 | Lean `failedSha : Option Nat` overwritten, then merged | exit 0 (unsound) | blocked: `fail_never_forgotten` + `sre_replay_blocked` prove the FAIL cannot be dropped |
| C4 | SHA-match with tree-mismatch (and vice versa) untested | n/a | `EditSha`/`EditTree` added; `gate_broken_sha`/`gate_broken_tree` caught, each path named |
| D5 | CI runs the PR head's runner and view | untrusted exec | CI runs the TRUSTED base copy; head is data only; actions pinned by SHA; no curl-to-shell |
| D6 | pre-push calls powershell.exe without a policy bypass | blocked under Restricted | `-NoProfile -ExecutionPolicy Bypass`; live push blocks, then passes, then blocks as stale |

## Second SRE pass: the three remaining gaps

| # | Gap | Before | After |
| --- | --- | --- | --- |
| 5 | the SHA-only check accepted the broader `gate_broken.tla` (extra breaks were ignored) | PASS exit 0 | FAIL exit 1 (`rules breaking unexpected FailedNeverMerges`); each check's hold/break sets are now exact |
| 7 | `failed_sha` was a scalar, and the non-monotone `EditSha` let a failed SHA be revisited and merged | TLC exit 1, 6-step trace `VerifyFail(1) -> Edit -> VerifyFail(2) -> EditSha(1) -> Verify -> Merge` | `failed_shas` is an append-only set; TLC exit 0, all rules hold, that trace is unreachable |
| head | CI checked out the PR head but never ran its spec, so a PR with a broken `gate.tla`/`Gate.lean` still passed | job exit 0 | the runner takes `-SpecRoot head/formal`; a broken head spec is caught (exit 1), a clean head passes (exit 0), a broken head Lean is caught (exit 1) |

## Third SRE pass (hardening, non-blocking)

SRE confirmed the gate holds for live enforcement and proved the untrusted-Lean
regex guard is not a sandbox (four elaboration-time bypasses). The guard stays as
hygiene only; the compile step itself is treated as untrusted.

| # | Item | Result |
| --- | --- | --- |
| a | a neighbouring `lakefile.lean` was executed during compile | the runner now copies ONLY the target Lean file into an EMPTY temp dir before compiling, so no lakefile/lean-toolchain is discovered. Proved: calling the tool directly on a dir with a malicious lakefile wrote its marker; the runner leaves the marker absent |
| b | elaboration-time DoS/OOM | the `formal-models` CI job now sets `timeout-minutes: 10` |
| c | runner-level untrusted code | README and the CI job now state the job must never get secrets or write permissions, must not use `pull_request_target`, and must not run on a self-hosted runner |
| d | a stale self-test snippet in this report | replaced with the current self-test output |

## Why each check now fails closed

- The **expected rules are pinned in the runner**, never read from the config
  under test, so deleting an invariant fails.
- Each check's **hold and break sets must match EXACTLY**: a rule must appear in
  the honest report's `## Rules that hold` list and in a broken report's own
  `## <rule> breaks` heading, and an unexpected hold or break fails (so a broader
  broken model cannot stand in for a targeted one).
- The **real artifacts** (`tlc.out`, `facts.json`) must exist and be non-empty.
- The tool is the **vendored** copy under `tool/statechart/`; a `STATECHART`
  override is refused unless it resolves to that exact file.
- `-SpecRoot <dir>` runs the checks over a separate tree (a PR head): only data
  files are read from it, the trusted view is always used, and an untrusted Lean
  file that evaluates at elaboration time (`#eval`, `run_cmd`, `@[extern]`, ...)
  is refused rather than compiled.

## Lean soundness (was: a false PASS)

The old model kept a scalar `failedSha : Option Nat`, so a FAIL for SHA 0 could be
overwritten by SHA 1, the head edited back to SHA 0, and the change merged.
`Gate.lean` now keeps `failed : List (Nat × Nat)` keyed by (repo, SHA), appended
only in `verifyFail`, and `verify` may re-run (so `safe_preserved` really uses its
hypothesis). `fail_monotone` / `fail_never_forgotten` prove a FAIL is never
forgotten; `merged_implies_matching_pass` and `merged_implies_no_fail` prove the
headline rule; `sre_replay_blocked` shows the reported replay cannot satisfy the
merge guard. Clean, exit 0, **axioms: None**.

## Live wiring

- **CI:** `formal-models` checks out the PR head as data and the **trusted base**
  as the thing that runs, then runs `trusted/formal/run_formal.ps1 -SpecRoot
  head/formal`, so the PR's own models are checked but its tooling never runs.
  Every action is pinned by commit SHA; Lean is a pinned artifact with a
  `sha256sum -c` check (no curl|sh). Documented caveat: under `on: pull_request`
  the workflow file itself comes from the head unless a Repository Ruleset makes
  it required; and compiling the head's Lean can still run `#eval` unless the
  runner's guard blocks it.
- **pre-push:** runs `formal/run_formal.ps1` with
  `-NoProfile -ExecutionPolicy Bypass`, fails closed if the runner is present but
  cannot run, and skips only on `VERIFICATION_SKIP_FORMAL=1`.
- **Live hook test:** unverified push blocked (exit 1); after a recorded PASS, the
  push succeeded (exit 0); after an edit it was blocked as stale (exit 1); and a
  scratch `formal/run_formal.ps1` that exits 1 blocked the push while one that
  exits 0 allowed it.

## What the model covers, and what it leaves out

It covers the verdict-to-revision binding (SHA **and** tree hash), FAIL-blocking
that cannot be overwritten, staleness for a SHA-only or tree-only move, and
deadlock-freedom, for one change in one repo; steps are **atomic** (no true
interleaving). It does **not** model concurrency, the receipt store's on-disk
format, the repo-identity field, or the real `check.py` - it verifies the *rule*,
not the implementation.

Real-gate risks that remain unmodeled (documented in `README.md`):
`repo_id()` URL mismatch (SSH vs HTTPS fails closed), concurrent/partial receipt
writes (no locking), `PASS+NOTES` tie-breaking (any FAIL wins, else latest), and
a dirty working tree (the gate hashes the committed tree, not the working copy).

## Unverified

- The GitHub Actions job was not executed (no CI here); the pinned SHAs and the
  base-checkout were reviewed, not run.
- `check.py` is not proven against the model; the correspondence is by reading,
  not a refinement proof.
