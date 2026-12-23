# release gate: evidence to verdict

A routine change merges with no human click only when tests chosen by the **trusted base** really ran
on that exact commit and passed. Everything else stops. A change to the judge itself still needs an
independent person.

This is a draft. It is built on a branch, opened as a draft pull request, and is **not** wired into
any ruleset. Nothing is deployed.

## Shape

`.github/workflows/release-gate.yml` is a small `pull_request_target` caller. It runs from the default
branch, never from the head, and pins the reusable workflow **by full commit SHA**. The reusable
workflow `.github/workflows/release-gate-reusable.yml` has four jobs:

| Job | Runs PR code | Token | Does |
|---|---|---|---|
| `plan` | no | `contents: read` | Reads config and policy from the base revision, maps every changed path, never the head. |
| `test` | yes | `contents: read`, no secrets, no write, no shared cache | Runs only the commands the policy names. The trusted step records each exit code and collected count. |
| `sign` | no | `id-token` + `attestations: write` (public repos only) | Builds and signs the statement. Never checks out the head. |
| `publish` | no | environment `release-gate` | Re-verifies everything, writes the receipt, posts the check `release-verdict`. |

## The two-commit question

The caller must pin the reusable workflow by full commit SHA, but that SHA only exists after the
reusable workflow is committed. So this lands in **two commits on one branch**:

1. commit 1 adds the reusable workflow and every other file;
2. commit 2 sets the caller's `uses:` pin to commit 1's SHA.

A `pull_request_target` caller only takes effect from the default branch, so the caller here is inert
until it merges. It does not need two pull requests.

## What each named refusal answers

Every refusal carries a stable code and the contract row it answers, so a red check is never a
mystery. `tools/release-gate/tests/test_gate.py` proves each one changes a single thing from a
positive control and is refused for its own reason.

| Row | Code | Refuses |
|---|---|---|
| N1 | `E_NO_RECEIPT`, `E_RECEIPT_STALE`, `E_HEAD_NOT_FRESH` | a new commit after a PASS; a receipt for an ancestor |
| N2 | `E_MISSING_FIELD`, `E_ARTIFACT_MISMATCH`, `E_STATEMENT_EDITED`, `E_STATEMENT_FOREIGN` | a byte changed; an edited statement; a statement from another PR |
| N3 | `E_TEST_FAILED` | a mapped test that fails |
| N4 | `E_SIGNER_MISMATCH`, `E_SIGNER_BRANCH`, `E_SIGNER_SHA` | signed by the PR's own workflow, a feature branch, or another signer |
| N5 | `E_APPROVAL_MISSING` | a protected path changed with no independent approval |
| N6 | `E_APP_UNSET`, `E_APP_MISMATCH` | the release App id unset (refuse, not skip) or the wrong App |
| N7 | `E_FAIL_HISTORY` | a FAIL deleted from the receipts branch, then a PASS |
| N8 | `E_POLICY_MISSING`, `E_POLICY_EMPTY`, `E_PATH_UNMAPPED`, `E_ZERO_TESTS`, `E_FORMAL_ONLY` | no policy, an unmapped path, or a check that collected nothing |
| N9 | `E_UNRUN_PASS` | a hand-typed PASS with no bound run |
| N11 | `E_APPROVAL_SELF`, `E_APPROVAL_STALE` | the App approving its own PR; an approval on an older head |

Rows that need live GitHub are marked **live only** in the tests and are not faked: a real App check
(N6), the real Sigstore signature and `gh attestation verify` (N2, N4), the `release-gate` environment
secret (N10) and a real merge-button call.

## Rules the code enforces

1. **Signer pin.** The certificate's signer workflow, signer ref and `buildSignerDigest` must equal the
   trusted policy's reusable workflow path, the default branch, and the pinned SHA. A `refs/pull/...`
   ref is refused: that is the pull request's own judge (PR #12's failure).
2. **Bindings.** `receipt.BOUND_FIELDS` is the whole set. A missing or an extra field is a refusal, so
   a statement cannot quietly grow a field a later reader would trust.
3. **Coverage.** `policy.mapped_checks` maps every changed path, including deletions, **both sides of a
   rename**, mode changes, symlinks and submodules. No policy, an empty policy, an unmapped path or a
   check that ran nothing is a stop, never a pass.
4. **Tests come from the base.** Test files, manifests and lockfiles are protected paths.
5. **Protected paths** (`.github/**`, `tools/release-gate/**`, `tools/verification-gate/**`,
   `.verification/**`) need an approval of the exact head by someone who is not the PR author or a
   commit author.
6. **FAIL is permanent.** `failhistory.history` walks every commit that ever touched
   `refs/heads/verification-receipts`, so deleting the FAIL file does not erase it.
7. **Freshness.** `publish` checks the head contains the base, and re-reads the head before posting.
8. **The receipt says only what ran.** Formal success alone is `NOT_EVALUATED`, never `PASS`.

## What Eve must set before this can run

The code is complete but inert. These are GitHub settings, not code:

- **Release App** (separate from `eveverifier`): permissions *checks: write*, *contents: read*,
  *pull requests: read*, *metadata: read*. Its id goes into `config/release-gate.json`
  `release_app_id`, replacing `null`. Until then the gate refuses with `E_APP_UNSET`.
- **Secret** `RELEASE_APP_TOKEN` as an **environment secret** on environment `release-gate`, limited to
  the default branch. Its key exists only in GitHub.
- **Trusted policy pin.** `signer_sha` in `config/release-gate.json` must be the commit the reusable
  workflow lands at; until then `E_SIGNER_SHA`.
- A ruleset (on a disposable `gate-lab` branch first) requiring the existing checks plus
  `release-verdict`.

## Live limits, stated plainly

- Code under test can influence its own process (for example, exit early with 0). The trusted test step
  records the collected count and the test names, which lowers the risk; it does not remove it.
- Anyone with repo admin can change the ruleset. The gate does not defend against an admin token held
  by an agent.
- `PASS` means "the mapped tests passed", not "the change is correct".
- Private repos (Telstar, Yeobaek) cannot get signed attestations on a Pro plan, so there `sign` is
  skipped by policy and the anchor is the App-authored check; the receipt must say
  `attestation: unavailable`, never pretend.

## Credit

The machine-receipt bridge is PR #12 `dbac7675` ("the staged bridge does what it says"). Its hash, tree,
runner and FAIL refusals passed the attack lab and are reused. What changes: the signer pin, repository
and App id come from trusted policy, and every bound field is required. PR #12 is not modified.

## Running the tests

```
uv run --no-project --with pytest python -m pytest -q tools/release-gate/tests
```
